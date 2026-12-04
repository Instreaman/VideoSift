use serde_json::{Value, json};
use std::io::Write;
use std::path::Path;
use std::process::{Command, Stdio};

fn cli(dir: &Path) -> Command {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_videosift"));
    cmd.arg("--data-dir").arg(dir).arg("knowledge");
    cmd
}

#[test]
fn transcript_to_reopenable_document_and_timestamped_evidence() {
    let dir = tempfile::tempdir().unwrap();
    let mut child = cli(dir.path())
        .arg("run")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let input = json!({"protocol_version":"0.1.0","task_id":"worker_5","video_id":"demo","language":"zh",
        "segments":[{"evidence_id":"e1","start_ms":7,"end_ms":17,"text":"公式：x+y","origin":"asr","confidence":null}]});
    child
        .stdin
        .take()
        .unwrap()
        .write_all(&serde_json::to_vec(&input).unwrap())
        .unwrap();
    let out = child.wait_with_output().unwrap();
    assert!(out.status.success());
    let status: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(status["state"], "succeeded");
    assert_eq!(status.get("token_usage"), Some(&Value::Null));
    let id = status["task_id"].as_str().unwrap();
    let read = |sub: &str| {
        let out = cli(dir.path()).args([sub, id]).output().unwrap();
        assert!(out.status.success());
        serde_json::from_slice::<Value>(&out.stdout).unwrap()
    };
    assert_eq!(read("status"), status);
    let doc = read("result");
    assert_eq!(doc["notes"][0]["expression"], "x+y");
    assert_eq!(doc["citations"][0]["start_ms"], 7);
    assert_eq!(read("evidence")["source_task_id"], "worker_5");
}

#[test]
fn explicit_real_request_is_rejected_before_opening_database_or_reading_input() {
    let dir = tempfile::tempdir().unwrap();
    let out = cli(dir.path())
        .args([
            "run",
            "--provider",
            "codex",
            "--allow-real",
            "--call-budget",
            "1",
        ])
        .output()
        .unwrap();
    assert_eq!(out.status.code(), Some(1));
    let err: Value = serde_json::from_slice(&out.stderr).unwrap();
    assert_eq!(err["code"], "configuration");
    assert!(err["message"].as_str().unwrap().contains("unavailable"));
    assert!(!dir.path().join("tasks.sqlite3").exists());
}

#[test]
fn invalid_stdin_fails_before_creating_a_task() {
    let dir = tempfile::tempdir().unwrap();
    let out = cli(dir.path()).arg("run").output().unwrap();
    assert_eq!(out.status.code(), Some(2));
    assert!(!dir.path().join("tasks.sqlite3").exists());
}

#[test]
fn illustrated_export_preserves_existing_output_and_rejects_unauthorized_source() {
    let dir = tempfile::tempdir().unwrap();
    let root = dir.path().join("authorized");
    std::fs::create_dir(&root).unwrap();
    // This source is deliberately outside the declared root. No decoder may run on it.
    let outside = dir.path().join("private-source.mp4");
    std::fs::write(&outside, b"synthetic").unwrap();
    let output = dir.path().join("reader.html");
    let tool = std::env::current_exe().unwrap();
    let run = || {
        let mut command = cli(dir.path());
        command.arg("illustrate");
        for (name, value) in [
            ("--root", root.as_path()),
            ("--video", outside.as_path()),
            ("--captions", Path::new("captions.vtt")),
            ("--ffmpeg", tool.as_path()),
            ("--ffprobe", tool.as_path()),
            ("--worker-python", tool.as_path()),
            ("--worker-dir", root.as_path()),
            ("--models", root.as_path()),
            ("--visual-cache", root.as_path()),
            ("--output", output.as_path()),
        ] {
            command.arg(name).arg(value);
        }
        command
            .arg("--visual-cache-sha256")
            .arg("0".repeat(64))
            .output()
            .unwrap()
    };
    std::fs::write(&output, b"existing reader").unwrap();
    let result = run();
    assert!(!result.status.success());
    let failure: Value = serde_json::from_slice(&result.stderr).unwrap();
    assert_eq!(failure["message"], "Export file already exists");
    assert_eq!(std::fs::read(&output).unwrap(), b"existing reader");
    std::fs::remove_file(&output).unwrap();
    let result = run();
    assert!(!result.status.success());
    let failure: Value = serde_json::from_slice(&result.stderr).unwrap();
    assert_eq!(failure["code"], "validation");
    assert!(!String::from_utf8_lossy(&result.stderr).contains("private-source"));
    assert!(!output.exists());
    assert!(!dir.path().join("tasks.sqlite3").exists());
}
