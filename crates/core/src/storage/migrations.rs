use std::path::Path;

use rusqlite::config::DbConfig::SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE;
use rusqlite::{Connection, MAIN_DB, OpenFlags, TransactionBehavior, backup::NO_PROGRESS};

use super::StorageError;

use super::publication;

#[cfg(test)]
mod tests;

pub(super) const APPLICATION_ID: i32 = 0x56534654; // VSFT
const MIGRATIONS: &[&str] = &[
    "CREATE TABLE processing_task (
        id INTEGER PRIMARY KEY,
        state TEXT NOT NULL
    ) STRICT;",
    "ALTER TABLE processing_task ADD COLUMN execution BLOB;
     ALTER TABLE processing_task ADD COLUMN checkpoint TEXT;
     ALTER TABLE processing_task ADD COLUMN output_ref TEXT;
     CREATE UNIQUE INDEX active_execution ON processing_task(execution)
         WHERE execution IS NOT NULL;",
    "CREATE TABLE cache_entry (
        cache_key TEXT PRIMARY KEY,
        object_id BLOB NOT NULL UNIQUE CHECK(length(object_id) = 32),
        digest BLOB NOT NULL CHECK(length(digest) = 32),
        byte_length INTEGER NOT NULL CHECK(byte_length >= 0),
        last_used INTEGER NOT NULL
     ) STRICT;
     CREATE INDEX cache_lru ON cache_entry(last_used);
     CREATE TABLE cache_reference (
        task_id INTEGER NOT NULL,
        cache_key TEXT NOT NULL,
        PRIMARY KEY(cache_key, task_id)
     ) STRICT;",
    "CREATE TABLE task_result (
        digest TEXT PRIMARY KEY CHECK(length(digest) = 64),
        content BLOB NOT NULL
     ) STRICT;
     ALTER TABLE processing_task RENAME COLUMN output_ref TO legacy_output_ref;
     ALTER TABLE processing_task ADD COLUMN output_ref TEXT REFERENCES task_result(digest);",
    "CREATE TABLE knowledge_request (
        task_id INTEGER PRIMARY KEY REFERENCES processing_task(id),
        provider TEXT NOT NULL,
        context BLOB NOT NULL,
        digest BLOB NOT NULL CHECK(length(digest)=32),
        error BLOB
     ) STRICT;
     CREATE TABLE suspended_provider (provider TEXT PRIMARY KEY) STRICT;",
    "CREATE TABLE pipeline_task (
        task_id INTEGER PRIMARY KEY REFERENCES processing_task(id),
        source BLOB NOT NULL, video_id TEXT NOT NULL, mode TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts BETWEEN 0 AND 100),
        error BLOB
     ) STRICT;",
];

fn checked_version(connection: &Connection, application_id: i32) -> Result<i32, StorageError> {
    let version: i32 = connection.pragma_query_value(None, "user_version", |row| row.get(0))?;
    if version > MIGRATIONS.len() as i32 {
        return Err(StorageError::NewerVersion(version));
    }
    let application: i32 =
        connection.pragma_query_value(None, "application_id", |row| row.get(0))?;
    if version == 0 && application == 0 {
        let empty: bool =
            connection.query_row("SELECT NOT EXISTS(SELECT 1 FROM sqlite_schema)", [], |r| {
                r.get(0)
            })?;
        if !empty {
            return Err(StorageError::ForeignDatabase);
        }
    } else if version <= 0 || application != application_id {
        return Err(StorageError::ForeignDatabase);
    }
    Ok(version)
}

/// Read the committed version, including any WAL frames, without opening a writer.
pub(super) fn preflight(path: &Path, application_id: i32) -> Result<i32, StorageError> {
    let mut reader = Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_ONLY)?;
    let tx = reader.transaction_with_behavior(TransactionBehavior::Deferred)?;
    match checked_version(&tx, application_id) {
        // SQLite cannot read a hot rollback journal without replaying it. Under
        // the core owner lock, recover a private copy to identify the committed
        // version before permitting SQLite to touch the original.
        Err(StorageError::Database(rusqlite::Error::SqliteFailure(code, _)))
            if code.extended_code == rusqlite::ffi::SQLITE_READONLY_ROLLBACK =>
        {
            let dir = tempfile::tempdir_in(path.parent().ok_or(StorageError::InvalidDirectory)?)?;
            let copy = dir.path().join("tasks.sqlite3");
            std::fs::copy(path, &copy)?;
            std::fs::copy(
                path.with_file_name("tasks.sqlite3-journal"),
                dir.path().join("tasks.sqlite3-journal"),
            )?;
            let snapshot = Connection::open_with_flags(&copy, OpenFlags::SQLITE_OPEN_READ_WRITE)?;
            checked_version(&snapshot, application_id)
        }
        result => result,
    }
}

pub(super) fn migrate(
    connection: &mut Connection,
    path: &Path,
    application_id: i32,
) -> Result<(), StorageError> {
    migrate_with_publisher(connection, path, application_id, publication::publish)
}

fn migrate_with_publisher(
    connection: &mut Connection,
    path: &Path,
    application_id: i32,
    publish: impl FnOnce(tempfile::NamedTempFile, &Path) -> std::io::Result<()>,
) -> Result<(), StorageError> {
    // If the locked recheck rejects a newer WAL, closing this connection must
    // not checkpoint it either. Restore SQLite's normal policy once admitted.
    connection.set_db_config(SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, true)?;
    let tx = connection.transaction_with_behavior(TransactionBehavior::Immediate)?;
    let version = checked_version(&tx, application_id)?;
    tx.set_db_config(SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, false)?;
    if version > 0 && version < MIGRATIONS.len() as i32 {
        // A second connection reads the committed snapshot while this transaction excludes writers.
        let temp = stage_backup(path, version)?;
        let destination = temp.path().with_extension("backup.sqlite3");
        publish(temp, &destination)?;
    }
    for (index, sql) in MIGRATIONS.iter().enumerate().skip(version as usize) {
        tx.execute_batch(sql)?;
        tx.pragma_update(None, "user_version", index as i32 + 1)?;
    }
    if version == 0 {
        tx.pragma_update(None, "application_id", application_id)?;
    }
    tx.commit()?;
    Ok(())
}

fn stage_backup(path: &Path, version: i32) -> Result<tempfile::NamedTempFile, StorageError> {
    let source = Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_ONLY)?;
    let directory = path
        .parent()
        .ok_or(StorageError::InvalidDirectory)?
        .join("backups");
    std::fs::create_dir_all(&directory)?;
    let temp = tempfile::Builder::new()
        .prefix(&format!("tasks-v{version}-"))
        .suffix(".tmp")
        .tempfile_in(directory)?;
    source.backup(MAIN_DB, temp.path(), NO_PROGRESS)?;
    temp.as_file().sync_all()?;
    Ok(temp)
}
