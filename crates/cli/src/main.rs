mod config;
mod knowledge;
mod pipeline;
use std::io::{self, BufRead, IsTerminal, Write};
use std::path::PathBuf;
use std::process::ExitCode;

use clap::{Parser, Subcommand};
use serde_json::{Value, json};
use videosift_core::mock_run::{MockRun, RunError, StageResult};
use videosift_core::storage::{StorageError, TaskStore};
use videosift_core::task::TaskState;

#[derive(Parser)]
#[command(
    name = "videosift",
    version,
    about = "Run VideoSift tasks and export evidence-bound knowledge"
)]
struct Cli {
    /// Existing private directory for this CLI's tasks and cache.
    #[arg(long)]
    data_dir: Option<PathBuf>,
    /// Read a versioned local store configuration instead of specifying --data-dir.
    #[arg(long, conflicts_with = "data_dir")]
    config: Option<PathBuf>,
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    /// Identify an explicitly selected original without opening a task store.
    VideoId { file: PathBuf },
    /// Prepare or migrate the per-user store settings, retaining the original.
    PrepareConfig { directory: PathBuf },
    /// Enqueue local extraction jobs or start the desktop core service.
    Pipeline {
        #[command(subcommand)]
        command: pipeline::Command,
    },
    /// Generate or inspect structured knowledge from a shared Transcript.
    Knowledge {
        #[command(subcommand)]
        command: knowledge::Command,
    },
    /// Create and execute a task with the built-in synthetic input.
    Run {
        /// Wait at the Worker checkpoint for 'continue' or 'cancel' on stdin.
        #[arg(long)]
        interactive: bool,
    },
    /// Show the durable state, checkpoint and published output reference.
    Status { task_id: TaskId },
    /// Read the verified UTF-8 summary published by a completed Mock task.
    Result { task_id: TaskId },
    /// Cancel a task in an idle store. For live work use the foreground input.
    Cancel { task_id: TaskId },
    /// Explicitly requeue and execute an interrupted task.
    Resume {
        task_id: TaskId,
        #[arg(long)]
        interactive: bool,
    },
}

type TaskId = std::num::NonZeroI64;

struct Failure {
    code: &'static str,
    message: &'static str,
    recoverable: bool,
    exit: u8,
}

impl Failure {
    fn validation(message: &'static str) -> Self {
        Self {
            code: "validation",
            message,
            recoverable: true,
            exit: 2,
        }
    }
}

impl From<StorageError> for Failure {
    fn from(err: StorageError) -> Self {
        let message = match err {
            StorageError::UnknownTask(_) => {
                return Self::validation("Unknown task ID in this store");
            }
            StorageError::Transition(_) => {
                return Self::validation("Command is invalid in this task state");
            }
            StorageError::AlreadyOpen => {
                "Store is busy; use the foreground process for live control"
            }
            StorageError::NewerVersion(_) => "Task database requires a newer version of VideoSift",
            StorageError::ForeignDatabase => {
                "Database belongs to a different pipeline; use a new private directory"
            }
            StorageError::CacheIntegrity => "Cache artifact failed integrity verification",
            StorageError::LegacyResultUnavailable => {
                return Self {
                    code: "storage",
                    message: "This older task has no verifiable result snapshot",
                    recoverable: false,
                    exit: 1,
                };
            }
            StorageError::ResultIntegrity => "Published task result failed integrity verification",
            _ => "Could not access the task store or cache; check the private directory and disk",
        };
        Self {
            code: "storage",
            message,
            recoverable: true,
            exit: 1,
        }
    }
}

impl From<RunError> for Failure {
    fn from(err: RunError) -> Self {
        match err {
            RunError::Storage(err) => err.into(),
            RunError::Scheduler(_) => Self {
                code: "internal",
                message: "Mock scheduler could not complete the step",
                recoverable: false,
                exit: 1,
            },
        }
    }
}

impl From<io::Error> for Failure {
    fn from(_: io::Error) -> Self {
        Self {
            code: "internal",
            message: "CLI input or output stream failed",
            recoverable: true,
            exit: 1,
        }
    }
}

fn emit(value: Value) -> Result<(), Failure> {
    let mut out = io::stdout().lock();
    writeln!(out, "{value}")?;
    out.flush()?;
    Ok(())
}

fn status(store: &TaskStore, id: i64) -> Result<(), Failure> {
    let task = store.task(id)?;
    emit(
        json!({"event": "task", "task_id": id.to_string(), "state": task.state,
        "checkpoint": task.checkpoint, "output_ref": task.output_ref}),
    )
}

fn continue_run(input: impl BufRead) -> Result<bool, Failure> {
    let mut bytes = Vec::new();
    input.take(16).read_until(b'\n', &mut bytes)?;
    let line = bytes.strip_suffix(b"\n").unwrap_or(&bytes);
    match line.strip_suffix(b"\r").unwrap_or(line) {
        b"continue" => Ok(true),
        b"cancel" | b"" => Ok(false),
        _ => Err(Failure::validation("Expected continue or cancel on stdin")),
    }
}

fn foreground_decision() -> Result<bool, Failure> {
    if io::stdin().is_terminal() {
        return continue_run(io::stdin().lock());
    }
    // This one-shot reader owns only stdin. Process exit releases a blocked pipe read.
    let (send, recv) = std::sync::mpsc::sync_channel(1);
    std::thread::Builder::new().spawn(move || {
        let _ = send.send(continue_run(io::stdin().lock()));
    })?;
    match recv.recv_timeout(std::time::Duration::from_secs(5)) {
        Ok(decision) => decision,
        Err(std::sync::mpsc::RecvTimeoutError::Timeout) => Err(Failure {
            code: "cancellation",
            message: "Pipe input timed out at the Worker checkpoint",
            recoverable: false,
            exit: 4,
        }),
        Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => {
            Err(io::Error::other("Input reader stopped").into())
        }
    }
}

fn report_cache_result(task: i64, stage: &str, result: StageResult) -> bool {
    if result == StageResult::CleanupPending {
        eprintln!(
            "{}",
            json!({"event":"warning", "code":"storage", "task_id":task.to_string(),
            "stage":stage, "message":"Cache repair committed; obsolete file cleanup needs retry"})
        );
    }
    result == StageResult::CacheHit
}

fn execute(cli: Cli, id: &mut Option<i64>) -> Result<u8, Failure> {
    if let Command::VideoId { file } = &cli.command {
        let root = file.parent().filter(|p| p.is_absolute());
        let (Some(root), Some(name)) = (root, file.file_name()) else {
            return Err(Failure::validation("Select an absolute local file"));
        };
        let source = videosift_core::local_file::validate_local_file(root, name.as_ref())
            .map_err(|_| Failure::validation("Cannot verify the selected local file"))?;
        emit(json!({"video_id": format!("video_{}", source.source_id())}))?;
        return Ok(0);
    }
    if let Command::PrepareConfig { directory } = cli.command {
        config::prepare(&directory)?;
        return Ok(0);
    }
    let data_dir = match (cli.data_dir, cli.config) {
        (Some(path), None) => path,
        (None, Some(path)) => config::store(&path)?,
        _ => return Err(Failure::validation("Specify --data-dir or --config")),
    };
    if let Command::Pipeline { command } = cli.command {
        return pipeline::run(&data_dir, command, id);
    }
    if let Command::Knowledge { command } = cli.command {
        return knowledge::run(&data_dir, command, id);
    }
    *id = match &cli.command {
        Command::VideoId { .. }
        | Command::PrepareConfig { .. }
        | Command::Knowledge { .. }
        | Command::Pipeline { .. } => {
            unreachable!()
        }
        Command::Run { .. } => None,
        Command::Status { task_id }
        | Command::Result { task_id }
        | Command::Cancel { task_id }
        | Command::Resume { task_id, .. } => Some(task_id.get()),
    };
    if id.is_some_and(|n| n < 1) {
        return Err(Failure::validation("Expected a positive task ID"));
    }
    let mut store = TaskStore::open_mock(&data_dir)?;
    if store.startup_cache_cleanup_error().is_some() {
        eprintln!(
            r#"{{"event":"warning","code":"storage","message":"Orphan cache cleanup needs retry"}}"#
        );
    }
    let (task, interactive) = match cli.command {
        Command::VideoId { .. }
        | Command::PrepareConfig { .. }
        | Command::Knowledge { .. }
        | Command::Pipeline { .. } => {
            unreachable!()
        }
        Command::Run { interactive } => (store.submit()?, interactive),
        Command::Resume {
            task_id,
            interactive,
        } => {
            store.resume(task_id.get())?;
            (task_id.get(), interactive)
        }
        Command::Status { task_id } => {
            status(&store, task_id.get())?;
            return Ok(0);
        }
        Command::Result { task_id } => {
            let bytes = store
                .task_result(task_id.get())?
                .ok_or(Failure::validation("Task has no completed result"))?;
            let summary = String::from_utf8(bytes)
                .map_err(|_| Failure::validation("Expected a UTF-8 Mock summary"))?;
            emit(json!({"event": "result", "task_id": task_id.to_string(), "summary": summary}))?;
            return Ok(0);
        }
        Command::Cancel { task_id } => {
            store.cancel(task_id.get())?;
            status(&store, task_id.get())?;
            return Ok(0);
        }
    };
    *id = Some(task);
    status(&store, task)?;
    let run = MockRun::start(&mut store, task)?;
    emit(
        json!({"event": "worker_checkpoint", "task_id": task.to_string(), "state": TaskState::Running,
        "cache_hit": report_cache_result(task, "worker", run.worker_result)}),
    )?;
    if interactive {
        match foreground_decision() {
            Ok(true) => {}
            decision => {
                run.cancel()?;
                status(&store, task)?;
                decision?;
                return Ok(3);
            }
        }
    }
    let result = run.complete()?;
    emit(
        json!({"event": "provider_completed", "task_id": task.to_string(), "cache_hit": report_cache_result(task, "provider", result)}),
    )?;
    status(&store, task)?;
    Ok(0)
}

fn main() -> ExitCode {
    let mut task_id = None;
    match execute(Cli::parse(), &mut task_id) {
        Ok(code) => ExitCode::from(code),
        Err(err) => {
            eprintln!(
                "{}",
                json!({"protocol_version": "0.1.0", "code": err.code,
                "message": err.message, "task_id": task_id.map(|id| id.to_string()), "recoverable": err.recoverable})
            );
            ExitCode::from(err.exit)
        }
    }
}
