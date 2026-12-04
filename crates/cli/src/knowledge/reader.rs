use super::{Failure, TaskId, emit};
use clap::Args;
use serde_json::json;
use std::io;
use std::path::{Path, PathBuf};
use videosift_core::knowledge::reader::{ReaderError, ReaderInput, SpeechConfig, illustrate};
use videosift_core::media::MediaTools;

#[derive(Args)]
pub(crate) struct Options {
    #[arg(long)]
    root: PathBuf,
    #[arg(long)]
    video: PathBuf,
    #[arg(long)]
    captions: PathBuf,
    /// Absolute FFprobe stream indices for multi-track sources.
    #[arg(long)]
    video_stream: Option<u32>,
    #[arg(long)]
    audio_stream: Option<u32>,
    #[arg(long, default_value="en", value_parser=["en"])]
    language: String,
    #[arg(long)]
    ffmpeg: PathBuf,
    #[arg(long)]
    ffprobe: PathBuf,
    /// Isolated Python interpreter with the pinned CPU inference dependencies.
    #[arg(long)]
    worker_python: PathBuf,
    /// Trusted application Worker directory.
    #[arg(long)]
    worker_dir: PathBuf,
    #[arg(long)]
    models: PathBuf,
    /// Optional pinned raw speech observations from this movie and recognizer configuration.
    #[arg(long, requires = "observations_sha256")]
    observations: Option<PathBuf>,
    #[arg(long, requires = "observations")]
    observations_sha256: Option<String>,
    /// Frozen formula model observations, keyed by the regenerated model input pixels.
    #[arg(
        long,
        requires = "visual_cache_sha256",
        conflicts_with = "formula_paddle_python"
    )]
    visual_cache: Option<PathBuf>,
    #[arg(long, requires = "visual_cache")]
    visual_cache_sha256: Option<String>,
    /// Optional isolated CPU interpreter for the second formula recognizer.
    #[arg(long)]
    formula_paddle_python: Option<PathBuf>,
    /// New file in an existing private output directory.
    #[arg(long)]
    output: PathBuf,
    /// Include a content-addressed copy of the original movie for time-linked playback.
    #[arg(long)]
    with_replay_media: bool,
    /// Re-export a completed task bound to the same source and evidence.
    #[arg(long)]
    task_id: Option<TaskId>,
}

impl Options {
    pub(super) fn export(&self, dir: &Path, id: &mut Option<i64>) -> Result<u8, Failure> {
        let tools = MediaTools::new(self.ffmpeg.clone(), self.ffprobe.clone())
            .map_err(|_| Failure::validation("Expected absolute media tool paths"))?;
        let input = ReaderInput {
            root: &self.root,
            video: &self.video,
            captions: &self.captions,
            language: &self.language,
            video_stream: self.video_stream,
            speech: SpeechConfig {
                python: &self.worker_python,
                worker_dir: &self.worker_dir,
                models: &self.models,
                audio_stream: self.audio_stream,
                cache: self
                    .observations
                    .as_deref()
                    .zip(self.observations_sha256.as_deref()),
            },
            visual_cache: self
                .visual_cache
                .as_deref()
                .zip(self.visual_cache_sha256.as_deref()),
            paddle_python: self.formula_paddle_python.as_deref(),
            with_replay_media: self.with_replay_media,
        };
        let (task, digest) = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()?
            .block_on(illustrate(
                &dir.canonicalize()?,
                input,
                &tools,
                &std::path::absolute(&self.output)?,
                self.task_id.map(TaskId::get),
            ))
            .map_err(|e| match e {
                ReaderError::Stage(message) => Failure::validation(message),
                ReaderError::Knowledge(k) => k.into(),
                ReaderError::Storage(s) => s.into(),
                ReaderError::Io(e) if e.kind() == io::ErrorKind::AlreadyExists => {
                    Failure::validation("Export file already exists")
                }
                ReaderError::Io(e) => e.into(),
                ReaderError::File(_) | ReaderError::Captions => {
                    Failure::validation("Invalid local captions or timing")
                }
                ReaderError::Budget => Failure::validation("Illustrated reader exceeds budget"),
                ReaderError::Media(_) => Failure::validation(
                    "Cannot verify the video, local observation job or source frame",
                ),
                ReaderError::Evidence => {
                    Failure::validation("Reader evidence does not match this source and task")
                }
            })?;
        *id = Some(task);
        emit(
            json!({"event":"illustrated_reader","task_id":task.to_string(),"blake3":digest.to_hex().as_str()}),
        )?;
        Ok(0)
    }
}
