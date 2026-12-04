use std::ffi::OsString;
use std::path::Path;
use std::time::Duration;

use tokio::sync::watch;

use crate::process::{Limits, ProcessError, ProcessSupervisor, Stream, Termination};

use super::MediaError;

pub(crate) struct ToolOutput {
    pub stdout: Vec<u8>,
    pub stderr: Vec<u8>,
}

pub(crate) enum OutputDeadline {
    Total(Duration),
    Records { per_record: Duration, count: u32 },
}

impl From<Duration> for OutputDeadline {
    fn from(value: Duration) -> Self {
        Self::Total(value)
    }
}

async fn cancellation(signal: &mut Option<watch::Receiver<bool>>) {
    if let Some(signal) = signal
        && signal.wait_for(|cancel| *cancel).await.is_ok()
    {
        return;
    }
    std::future::pending().await
}

pub(super) async fn capture(
    program: &Path,
    args: Vec<OsString>,
    limit: usize,
    cancel: Option<watch::Receiver<bool>>,
) -> Result<ToolOutput, MediaError> {
    capture_for(program, args, limit, cancel, Duration::from_secs(30)).await
}

async fn capture_for(
    program: &Path,
    args: Vec<OsString>,
    limit: usize,
    cancel: Option<watch::Receiver<bool>>,
    run_timeout: Duration,
) -> Result<ToolOutput, MediaError> {
    capture_input(program, args, limit, cancel, run_timeout, &[]).await
}

pub(crate) async fn capture_input(
    program: &Path,
    args: Vec<OsString>,
    limit: usize,
    cancel: Option<watch::Receiver<bool>>,
    run_timeout: impl Into<OutputDeadline>,
    request: &[u8],
) -> Result<ToolOutput, MediaError> {
    capture_bounded(
        program,
        args,
        limit,
        256 * 1024,
        cancel,
        run_timeout,
        request,
    )
    .await
}

pub(super) async fn capture_bounded(
    program: &Path,
    args: Vec<OsString>,
    limit: usize,
    stderr_limit: usize,
    mut cancel: Option<watch::Receiver<bool>>,
    run_timeout: impl Into<OutputDeadline>,
    request: &[u8],
) -> Result<ToolOutput, MediaError> {
    use crate::process::ProcessSpec;
    let deadline = run_timeout.into();
    let (run_timeout, interval) = match deadline {
        OutputDeadline::Total(t) => (t, t),
        OutputDeadline::Records { per_record, count } => (per_record * count, per_record),
    };

    if cancel.as_ref().is_some_and(|signal| *signal.borrow()) {
        return Err(MediaError::Cancelled);
    }
    let mut supervisor = ProcessSupervisor::new(1, 1)?;
    let task = supervisor.submit()?;
    let execution = supervisor
        .dispatch(
            ProcessSpec {
                program: program.into(),
                args,
            },
            Limits {
                pipe_chunks: 4,
                run_timeout,
                cancel_grace: Duration::from_millis(200),
                cleanup_timeout: Duration::from_secs(5),
            },
        )?
        .ok_or(ProcessError::NotManaged)?;
    let mut output = ToolOutput {
        stdout: Vec::new(),
        stderr: Vec::new(),
    };
    let exchange = async {
        if !request.is_empty() {
            supervisor.try_send_input(execution, request)?;
        }
        supervisor.close_input(execution)?;
        let mut until = tokio::time::Instant::now() + interval;
        while let Some(chunk) = match deadline {
            OutputDeadline::Total(_) => supervisor.recv_output(execution).await?,
            OutputDeadline::Records { .. } => {
                tokio::time::timeout_at(until, supervisor.recv_output(execution))
                    .await
                    .map_err(|_| MediaError::Timeout)??
            }
        } {
            if matches!(deadline, OutputDeadline::Records { .. })
                && chunk.stream == Stream::Stdout
                && chunk.bytes.contains(&b'\n')
            {
                until = tokio::time::Instant::now() + interval;
            }
            let (destination, bound) = match chunk.stream {
                Stream::Stdout => (&mut output.stdout, limit),
                Stream::Stderr => (&mut output.stderr, stderr_limit),
            };
            if chunk.bytes.len() > bound - destination.len() {
                return Err(MediaError::OutputLimit);
            }
            destination.extend(chunk.bytes);
        }
        Ok(supervisor.settle(execution).await?)
    };
    let report = tokio::select! {
        biased;
        () = cancellation(&mut cancel) => Err(MediaError::Cancelled),
        result = exchange => result,
    };
    let report = match report {
        Ok(report) => report,
        Err(error) => {
            // A failed settle already reported incomplete cleanup; retain that error.
            if !matches!(
                error,
                MediaError::Process(ProcessError::CleanupIncomplete | ProcessError::RunnerStopped)
            ) {
                supervisor.cancel(task)?;
                supervisor.settle(execution).await?;
            }
            return Err(error);
        }
    };
    match report.termination {
        Termination::TimedOut => Err(MediaError::Timeout),
        Termination::Cancelled { .. } => Err(MediaError::Cancelled),
        Termination::Exited { success: true } if !report.pipe_failed => Ok(output),
        _ => Err(MediaError::ToolFailed),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    fn python() -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).join(if cfg!(windows) {
            "../../worker/.venv/Scripts/python.exe"
        } else {
            "../../worker/.venv/bin/python"
        })
    }

    fn script(code: &str) -> Vec<OsString> {
        ["-I", "-c", code].into_iter().map(Into::into).collect()
    }

    #[tokio::test]
    async fn drains_both_pipes_and_rejects_overflow() {
        let args = script(
            "import sys, threading; t=threading.Thread(target=lambda: sys.stderr.buffer.write(b'e'*90000)); t.start(); sys.stdout.buffer.write(b'o'*90000); t.join()",
        );
        let output = capture(&python(), args.clone(), 90_000, None)
            .await
            .unwrap();
        assert_eq!(output.stdout, vec![b'o'; 90_000]);
        assert_eq!(output.stderr, vec![b'e'; 90_000]);
        assert!(matches!(
            capture(&python(), args, 89_999, None).await,
            Err(MediaError::OutputLimit)
        ));
    }

    #[tokio::test]
    async fn partial_ocr_record_does_not_extend_its_deadline() {
        let result = capture_input(&python(),
            script("import sys,time; print('[0,[]]',flush=True); sys.stdout.write('[1,'); sys.stdout.flush(); time.sleep(2); print('[]]')"),
            1024, None, OutputDeadline::Records { per_record: Duration::from_secs(1), count: 4 }, &[]).await;
        assert!(matches!(result, Err(MediaError::Timeout)));
    }

    #[tokio::test]
    async fn timed_out_tool_does_not_return_partial_output() {
        let result = capture_for(
            &python(),
            script("import time; print('partial', flush=True); time.sleep(60)"),
            4096,
            None,
            Duration::from_secs(1),
        )
        .await;
        assert!(matches!(result, Err(MediaError::Timeout)));
    }

    #[tokio::test]
    async fn running_tool_is_cancelled_after_signalling_start() {
        let directory = tempfile::tempdir().unwrap();
        let marker = directory.path().join("started");
        let mut args =
            script("import pathlib,sys,time; pathlib.Path(sys.argv[1]).touch(); time.sleep(60)");
        args.push(marker.clone().into());
        let (request, signal) = watch::channel(false);
        let trigger = async {
            tokio::time::timeout(Duration::from_secs(5), async {
                while !marker.exists() {
                    tokio::time::sleep(Duration::from_millis(10)).await;
                }
                request.send(true).unwrap();
            })
            .await
            .unwrap();
        };
        let program = python();
        let (result, ()) = tokio::join!(capture(&program, args, 4096, Some(signal)), trigger);
        assert!(matches!(result, Err(MediaError::Cancelled)));
    }
}
