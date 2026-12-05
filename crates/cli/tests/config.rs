use std::fs;
use std::process::{Command, Output};

#[test]
fn original_video_id_matches_the_file_bytes_without_a_store() {
    let dir = tempfile::tempdir().unwrap();
    let file = dir.path().join("original file.mp4");
    fs::write(&file, b"abc").unwrap();
    let result = cli(&["video-id".as_ref(), "--".as_ref(), file.as_os_str()]);
    assert!(result.status.success());
    let body: serde_json::Value = serde_json::from_slice(&result.stdout).unwrap();
    assert_eq!(
        body["video_id"],
        "video_6437b3ac38465133ffb63b75273a8db548c558465d79db03fd359c6cd5bd9d85"
    );
    fs::remove_file(&file).unwrap();
    assert!(
        !cli(&["video-id".as_ref(), file.as_os_str()])
            .status
            .success()
    );
}

fn cli(args: &[&std::ffi::OsStr]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_videosift"))
        .args(args)
        .output()
        .unwrap()
}

#[test]
fn store_configuration_is_migrated_once_and_resolves_relative_to_its_file() {
    let root = tempfile::tempdir().unwrap();
    let dir = root.path();
    let store = dir.join("custom store");
    fs::create_dir(&store).unwrap();
    let old = dir.join("settings.v1.json");
    let new = dir.join("settings.v2.json");
    let original = br#"{"schema_version":1,"data_dir":"custom store"}"#;
    fs::write(&old, original).unwrap();
    let prepare = || cli(&["prepare-config".as_ref(), dir.as_os_str()]);
    assert!(prepare().status.success());
    assert_eq!(fs::read(&old).unwrap(), original);
    let config = fs::read(&new).unwrap();
    assert!(prepare().status.success());
    assert_eq!(fs::read(&new).unwrap(), config);
    let run = cli(&["--config".as_ref(), new.as_os_str(), "run".as_ref()]);
    assert!(run.status.success());
    assert!(store.join("tasks.sqlite3").is_file());
    for invalid in [
        r#"{"schema_version":9,"storage":{"directory":"custom store"}}"#,
        r#"{"schema_version":2,"storage":{"directory":"../other"}}"#,
        "{",
    ] {
        fs::write(&new, invalid).unwrap();
        assert!(!prepare().status.success());
        assert!(
            !cli(&["--config".as_ref(), new.as_os_str(), "run".as_ref()])
                .status
                .success()
        );
        assert_eq!(fs::read(&new).unwrap(), invalid.as_bytes());
    }
}
