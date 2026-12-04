use super::Failure;
use serde::{Deserialize, Serialize};
use std::fs::File;
use std::io::{ErrorKind, Read, Write};
use std::path::{Component, Path, PathBuf};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Legacy {
    schema_version: u32,
    data_dir: PathBuf,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Settings {
    schema_version: u32,
    storage: Storage,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Storage {
    directory: PathBuf,
}

#[derive(Deserialize)]
#[serde(untagged)]
enum Version {
    Current(Settings),
    Legacy(Legacy),
}

fn invalid() -> Failure {
    Failure::validation("Invalid or unsupported store configuration")
}

fn read(path: &Path) -> Result<Option<(u32, PathBuf)>, Failure> {
    let file = match File::open(path) {
        Err(e) if e.kind() == ErrorKind::NotFound => return Ok(None),
        other => other.map_err(|_| invalid())?,
    };
    if !file.metadata().map_err(|_| invalid())?.is_file() {
        return Err(invalid());
    }
    let mut bytes = Vec::new();
    file.take(8193)
        .read_to_end(&mut bytes)
        .map_err(|_| invalid())?;
    if bytes.len() > 8192 {
        return Err(invalid());
    }
    let value = match serde_json::from_slice(&bytes).map_err(|_| invalid())? {
        Version::Current(s) if s.schema_version == 2 => (2, s.storage.directory),
        Version::Legacy(s) if s.schema_version == 1 => (1, s.data_dir),
        _ => return Err(invalid()),
    };
    if value.1.as_os_str().is_empty()
        || (!value.1.is_absolute()
            && !value
                .1
                .components()
                .all(|c| matches!(c, Component::Normal(_))))
    {
        return Err(invalid());
    }
    Ok(Some(value))
}

pub(super) fn store(path: &Path) -> Result<PathBuf, Failure> {
    let (_, directory) = read(path)?.ok_or_else(invalid)?;
    Ok(path.parent().ok_or_else(invalid)?.join(directory))
}

pub(super) fn prepare(root: &Path) -> Result<(), Failure> {
    // The caller provides a private settings directory. Never open its task database here.
    let current = root.join("settings.v2.json");
    match read(&current)? {
        Some((2, _)) => return Ok(()),
        Some(_) => return Err(invalid()),
        None => (),
    }
    let directory = match read(&root.join("settings.v1.json"))? {
        Some((1, dir)) => dir,
        Some(_) => return Err(invalid()),
        None => PathBuf::from("tasks"),
    };
    let settings = Settings {
        schema_version: 2,
        storage: Storage { directory },
    };
    let mut temp = tempfile::NamedTempFile::new_in(root).map_err(|_| invalid())?;
    serde_json::to_writer_pretty(temp.as_file_mut(), &settings).map_err(|_| invalid())?;
    temp.write_all(b"\n")
        .and_then(|()| temp.as_file().sync_all())
        .map_err(|_| invalid())?;
    match temp.persist_noclobber(&current) {
        Ok(_) => Ok(()),
        Err(e)
            if e.error.kind() == ErrorKind::AlreadyExists
                && matches!(read(&current)?, Some((2, _))) =>
        {
            Ok(())
        }
        Err(_) => Err(invalid()),
    }
}
