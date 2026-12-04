//! Source-bound illustrated export. The ordinary provider document stays independently verifiable.
pub(crate) mod captions;
mod composition;
mod excerpt;
mod figures;
mod packet;
mod publication;
mod speech;

use super::{Context, KnowledgeError, ProviderId, checked_document, execute};
use crate::local_file::LocalFileError;
use crate::media::visual::{VisualCitation, VisualConfig};
use crate::media::{MediaError, MediaTools, StagedMedia, StreamKind};
use crate::mock::MockProvider;
use crate::storage::{StorageError, TaskStore};
use serde_json::{Value, json};
use std::io::{self, Read, Seek, Write};
use std::path::Path;

const SOURCE_BUDGET: usize = 32 * 1024;
const IMAGE_BUDGET: usize = 64 * 1024 * 1024;

#[derive(Debug, thiserror::Error)]
pub enum ReaderError {
    #[error("Expected plain, ordered WebVTT cues within the original video duration")]
    Captions,
    #[error("Stored source or note does not match this export")]
    Evidence,
    #[error("Illustrated export exceeds its resource budget")]
    Budget,
    #[error(transparent)]
    File(#[from] LocalFileError),
    #[error(transparent)]
    Media(#[from] MediaError),
    #[error("{0}")]
    Stage(&'static str),
    #[error(transparent)]
    Knowledge(#[from] KnowledgeError),
    #[error(transparent)]
    Storage(#[from] StorageError),
    #[error("Could not publish the local export")]
    Io(#[from] io::Error),
}

impl ReaderError {
    fn at(self, stage: &'static str) -> Self {
        if matches!(self, Self::Evidence) {
            Self::Stage(stage)
        } else {
            self
        }
    }
}

pub struct ReaderInput<'a> {
    pub root: &'a Path,
    pub video: &'a Path,
    pub captions: &'a Path,
    pub language: &'a str,
    pub video_stream: Option<u32>,
    pub speech: SpeechConfig<'a>,
    pub visual_cache: Option<(&'a Path, &'a str)>,
    pub paddle_python: Option<&'a Path>,
    pub with_replay_media: bool,
}

pub struct SpeechConfig<'a> {
    pub python: &'a Path,
    pub worker_dir: &'a Path,
    pub models: &'a Path,
    pub audio_stream: Option<u32>,
    pub cache: Option<(&'a Path, &'a str)>,
}

fn escape(text: &str) -> String {
    text.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&#39;")
}

fn time_label(ms: u64) -> String {
    format!("{:02}:{:02}.{:03}", ms / 60_000, ms / 1000 % 60, ms % 1000)
}

/// Rebuild a reader from the authorized source pair. A supplied task must own that source.
pub async fn illustrate(
    scratch: &Path,
    input: ReaderInput<'_>,
    tools: &MediaTools,
    output: &Path,
    existing_task: Option<i64>,
) -> Result<(i64, blake3::Hash), ReaderError> {
    let parent = output
        .parent()
        .filter(|p| p.is_absolute())
        .ok_or_else(|| io::Error::from(io::ErrorKind::InvalidInput))?;
    if output.try_exists()? {
        return Err(io::Error::from(io::ErrorKind::AlreadyExists).into());
    }
    let mut temp = tempfile::NamedTempFile::new_in(parent)?;
    let media = StagedMedia::open(input.root, input.video, scratch, None).await?;
    let info = tools.probe(&media, None).await?;
    let stream = info.select(StreamKind::Video, input.video_stream)?;
    let duration = info.duration_ms.ok_or(ReaderError::Captions)?;
    let (mut source, external) = captions::load(
        input.root,
        input.captions,
        media.source_id(),
        input.language,
    )?;
    if source["segments"]
        .as_array()
        .ok_or(ReaderError::Captions)?
        .iter()
        .any(|s| s["end_ms"].as_u64().is_none_or(|end| end > duration))
    {
        return Err(ReaderError::Captions);
    }
    if input.language != "en" {
        return Err(ReaderError::Captions);
    }
    let recovered = speech::recover(
        &input.speech,
        &media,
        &info,
        stream,
        tools,
        scratch,
        &external,
    )
    .await
    .map_err(|err| match err {
        ReaderError::Media(_) => {
            ReaderError::Stage("Could not compute or verify the speech observations")
        }
        e => e,
    })?;
    let decoded = recovered["transcript"]["segments"]
        .as_array()
        .ok_or(ReaderError::Evidence)?;
    let parsed = source["segments"].as_array().ok_or(ReaderError::Captions)?;
    if decoded.len() != parsed.len()
        || decoded.iter().zip(parsed).any(|(a, b)| {
            ["text", "start_ms", "end_ms"]
                .iter()
                .any(|k| a[*k] != b[*k])
        })
    {
        return Err(ReaderError::Evidence);
    }
    source["segments"] = Value::Array(
        recovered["cards"]
            .as_array()
            .ok_or(ReaderError::Evidence)?
            .iter()
            .map(|c| c["segment"].clone())
            .collect(),
    );
    let bytes = serde_json::to_vec(&source).expect("owned transcript");
    let initial = Context::from_transcript(&bytes)?;
    let citations = initial.as_json()["evidence"]
        .as_array()
        .ok_or(ReaderError::Evidence)?
        .iter()
        .map(|c| {
            Ok(VisualCitation {
                evidence_id: c["evidence_id"]
                    .as_str()
                    .ok_or(ReaderError::Evidence)?
                    .to_owned(),
                start_ms: c["start_ms"].as_u64().ok_or(ReaderError::Evidence)?,
                end_ms: c["end_ms"].as_u64().ok_or(ReaderError::Evidence)?,
            })
        })
        .collect::<Result<Vec<_>, ReaderError>>()?;
    let visual_entry = input.speech.worker_dir.join("reader_visual_job.py");
    let mut claims = Vec::new();
    for card in recovered["cards"].as_array().ok_or(ReaderError::Evidence)? {
        for member in card["members"].as_array().ok_or(ReaderError::Evidence)? {
            let i = member["unit_index"]
                .as_u64()
                .and_then(|n| usize::try_from(n).ok())
                .ok_or(ReaderError::Evidence)?;
            let unit = recovered["units"].get(i).ok_or(ReaderError::Evidence)?;
            let text = member["text"].as_str().ok_or(ReaderError::Evidence)?;
            if !unit["text"]
                .as_str()
                .is_some_and(|t| !text.is_empty() && t.contains(text))
            {
                return Err(ReaderError::Evidence);
            }
            claims.push(json!({"text":text,"start_ms":unit["start_ms"],"end_ms":unit["end_ms"]}));
        }
    }
    let config = VisualConfig {
        claims: &claims,
        stream,
        python: input.speech.python,
        worker: &visual_entry,
        cache: input.visual_cache,
        models: input.speech.models,
        paddle_python: input.paddle_python,
        scratch,
    };
    let visual = tools
        .reader_visual(&media, &info, &config, &citations)
        .await
        .map_err(|_| ReaderError::Stage("Could not verify the original board observations"))?;
    let publisher = publication::Publisher {
        media: &media,
        info: &info,
        stream,
        tools,
        with_replay: input.with_replay_media,
    };
    let (revision, terminal, expected) = composition::compose(
        &input.speech,
        &recovered,
        &visual,
        scratch,
        &publisher,
        &source,
    )
    .await?;
    let mut bound = expected.as_json().clone();
    let mut store = TaskStore::open(scratch)?;
    let task = match existing_task {
        Some(task) => task,
        None => {
            let task = store.submit_knowledge(expected, ProviderId::Mock)?;
            execute(&mut store, task, &MockProvider).await?;
            task
        }
    };
    let request = store.knowledge_context(task)?;
    bound["task_id"] = json!(task.to_string());
    if request != bound {
        return Err(ReaderError::Evidence);
    }
    let bytes = store.task_result(task)?.ok_or(ReaderError::Evidence)?;
    checked_document(&bytes, &request).map_err(|_| ReaderError::Evidence)?;
    drop(store);
    publisher
        .write(&mut temp, task, &recovered, &visual, &revision, &terminal)
        .await?;
    temp.as_file_mut().sync_all()?;
    temp.as_file_mut().rewind()?;
    let digest = blake3::Hasher::new()
        .update_reader(temp.as_file_mut())?
        .finalize();
    let name = format!("reader-{task}.blake3");
    if existing_task.is_some() {
        let mut previous = Vec::new();
        crate::local_file::open_authorized(scratch, Path::new(&name))?
            .take(33)
            .read_to_end(&mut previous)?;
        if previous != digest.as_bytes() {
            return Err(ReaderError::Evidence);
        }
    } else {
        let mut receipt = tempfile::NamedTempFile::new_in(scratch)?;
        receipt.write_all(digest.as_bytes())?;
        receipt.as_file().sync_all()?;
        receipt
            .persist_noclobber(scratch.join(name))
            .map_err(|e| e.error)?;
    }
    if input.with_replay_media {
        let name = format!(
            "video_{}.mp4",
            recovered["video_sha256"]
                .as_str()
                .ok_or(ReaderError::Evidence)?
        );
        if output == parent.join(&name) {
            return Err(ReaderError::Evidence);
        }
        media.publish_replay(parent, &name)?;
    }
    temp.persist_noclobber(output).map_err(|err| err.error)?;
    Ok((task, digest))
}
