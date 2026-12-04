use super::{Failure, TaskId, emit};
use clap::{Args, Subcommand};
use std::path::{Path, PathBuf};
use videosift_core::{
    media::MediaTools,
    pipeline::{self, Mode, Source, Tools},
    service,
    storage::TaskStore,
    task::TaskState,
};

#[derive(Subcommand)]
pub(super) enum Command {
    /// Register one explicitly authorized source in a stopped service's private store.
    Enqueue {
        #[arg(long)]
        root: PathBuf,
        #[arg(long)]
        video: PathBuf,
        #[arg(long)]
        captions: Option<PathBuf>,
        #[arg(long, default_value = "fast")]
        mode: Mode,
        #[arg(long, default_value = "zh")]
        language: String,
        #[arg(long)]
        audio_stream: Option<u32>,
        #[arg(long)]
        video_stream: Option<u32>,
        #[arg(long)]
        paused: bool,
    },
    /// Execute one queued job in the foreground.
    Run {
        task_id: TaskId,
        #[command(flatten)]
        tools: Runtime,
    },
    /// Serve desktop requests and consume queued jobs.
    Serve {
        #[command(flatten)]
        tools: Runtime,
    },
    /// Show the same ProcessingTask returned to desktop clients when the service is stopped.
    Status { task_id: TaskId },
}

#[derive(Args)]
pub(super) struct Runtime {
    #[arg(long)]
    ffmpeg: PathBuf,
    #[arg(long)]
    ffprobe: PathBuf,
    #[arg(long)]
    worker_python: PathBuf,
    #[arg(long)]
    worker_dir: PathBuf,
    #[arg(long)]
    models: PathBuf,
}
impl Runtime {
    fn options(self, dir: &Path) -> Result<Tools, Failure> {
        if ![&self.worker_python, &self.worker_dir, &self.models]
            .iter()
            .all(|p| p.is_absolute())
        {
            return Err(Failure::validation(
                "Expected absolute trusted Worker and model paths",
            ));
        }
        Ok(Tools {
            media: MediaTools::new(self.ffmpeg, self.ffprobe)
                .map_err(|_| Failure::validation("Expected absolute media tool paths"))?,
            python: self.worker_python,
            worker: self.worker_dir,
            models: self.models,
            scratch: dir.canonicalize()?,
        })
    }
}

pub(super) fn run(dir: &Path, cmd: Command, owner: &mut Option<i64>) -> Result<u8, Failure> {
    let mut db = TaskStore::open(dir)?;
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()?;
    match cmd {
        Command::Enqueue {
            root,
            video,
            captions,
            mode,
            language,
            audio_stream,
            video_stream,
            paused,
        } => {
            let source = Source::local(
                &root,
                &video,
                captions.as_deref(),
                &language,
                audio_stream,
                video_stream,
            )
            .map_err(|_| {
                Failure::validation("Expected an authorized nonempty source and valid language")
            })?;
            let id = db.enqueue_pipeline(&source, mode, paused)?;
            *owner = Some(id);
            emit(db.pipeline_status(id)?)?;
        }
        Command::Run { task_id, tools } => {
            let id = task_id.get();
            *owner = Some(id);
            let options = tools.options(dir)?;
            let (_tx, cancel) = tokio::sync::watch::channel(false);
            let state = runtime.block_on(pipeline::execute(&mut db, id, &options, cancel))?;
            emit(db.pipeline_status(id)?)?;
            if state != TaskState::Succeeded {
                return Ok(1);
            }
        }
        Command::Serve { tools } => {
            let options = tools.options(dir)?;
            tokio::task::LocalSet::new().block_on(&runtime, service::serve(db, options))?;
        }
        Command::Status { task_id } => {
            *owner = Some(task_id.get());
            emit(db.pipeline_status(task_id.get())?)?;
        }
    }
    Ok(0)
}
