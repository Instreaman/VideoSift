//! Durable local source pipelines. SQLite owns task state and immutable results.
use crate::knowledge::{Context, LlmProvider, MAX_INPUT_BYTES, checked_document, reader::captions};
use crate::local_file::{LocalFileError, identify, open_authorized};
use crate::media::{MAX_SOURCE, MediaTools, MediaWindow, StagedMedia};
use crate::mock::MockProvider;
use crate::storage::{ExecutionTicket, StorageError, TaskStore};
use crate::task::TaskState;
use crate::worker::{CpuTranscription, cpu_transcribe};
use serde::{Deserialize, Serialize};
use serde_json::json;
use std::path::{Path, PathBuf};
use tokio::sync::watch;

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Mode {
    Fast,
    Standard,
    Deep,
}
impl Mode {
    pub fn name(self) -> &'static str {
        match self {
            Self::Fast => "fast",
            Self::Standard => "standard",
            Self::Deep => "deep",
        }
    }
}
impl std::str::FromStr for Mode {
    type Err = &'static str;
    fn from_str(value: &str) -> Result<Self, Self::Err> {
        match value {
            "fast" => Ok(Self::Fast),
            "standard" => Ok(Self::Standard),
            "deep" => Ok(Self::Deep),
            _ => Err("expected fast, standard or deep"),
        }
    }
}

#[derive(Serialize, Deserialize)]
pub struct Source {
    root: PathBuf,
    video: PathBuf,
    digest: String,
    captions: Option<(PathBuf, String)>,
    audio_stream: Option<u32>,
    video_stream: Option<u32>,
    language: String,
}
impl Source {
    pub fn local(
        root: &Path,
        video: &Path,
        captions: Option<&Path>,
        language: &str,
        audio_stream: Option<u32>,
        video_stream: Option<u32>,
    ) -> Result<Self, LocalFileError> {
        if !matches!(language, "en" | "zh" | "ja" | "ko" | "yue" | "auto") {
            return Err(LocalFileError::InvalidPath);
        }
        let digest = identify(open_authorized(root, video)?, MAX_SOURCE)?
            .source_id()
            .to_owned();
        let captions = captions
            .map(|path| {
                identify(open_authorized(root, path)?, MAX_INPUT_BYTES as u64)
                    .map(|file| (path.to_owned(), file.source_id().to_owned()))
            })
            .transpose()?;
        Ok(Self {
            root: root.to_owned(),
            video: video.to_owned(),
            digest,
            captions,
            language: language.into(),
            audio_stream,
            video_stream,
        })
    }
    pub(crate) fn video_id(&self) -> String {
        format!("video_{}", self.digest)
    }
}

pub struct Tools {
    pub media: MediaTools,
    pub python: PathBuf,
    pub worker: PathBuf,
    pub models: PathBuf,
    pub scratch: PathBuf,
}

#[derive(Debug, thiserror::Error)]
enum StepError {
    #[error("Stopped at an execution boundary")]
    Stopped,
    #[error(transparent)]
    Storage(#[from] StorageError),
    #[error("{1}")]
    Invalid(&'static str, &'static str),
}

struct Run<'a> {
    db: &'a mut TaskStore,
    ticket: &'a ExecutionTicket,
    id: i64,
    tools: &'a Tools,
    cancel: watch::Receiver<bool>,
}
impl Run<'_> {
    fn boundary(&mut self, stage: &str) -> Result<(), StepError> {
        match self.db.task(self.id)?.state {
            TaskState::PauseRequested => {
                self.db.acknowledge_pause(self.ticket, stage)?;
                Err(StepError::Stopped)
            }
            TaskState::CancelRequested => {
                self.db.acknowledge_cancel(self.ticket)?;
                Err(StepError::Stopped)
            }
            _ => Ok(self.db.save_checkpoint(self.ticket, stage)?),
        }
    }

    async fn process(&mut self, source: Source, mode: Mode) -> Result<(), StepError> {
        self.boundary("resolve")?;
        let media = StagedMedia::open(
            &source.root,
            &source.video,
            &self.tools.scratch,
            Some(&self.cancel),
        )
        .await
        .map_err(|_| StepError::Invalid("source", "Could not stage authorized media"))?;
        if media.source_id().to_hex().as_str() != source.digest {
            return Err(StepError::Invalid("source", "Source changed after enqueue"));
        }
        self.boundary("metadata")?;
        let info = self
            .tools
            .media
            .probe(&media, Some(self.cancel.clone()))
            .await
            .map_err(|_| StepError::Invalid("media", "Media probe failed"))?;
        let duration = info
            .duration_ms
            .filter(|d| (1..=7_200_000).contains(d))
            .ok_or(StepError::Invalid(
                "media",
                "Expected a known duration of at most two hours",
            ))?;
        let video_id = source.video_id();
        let task_id = self.id.to_string();
        self.boundary("subtitle")?;
        let subtitles = if let Some((file, digest)) = &source.captions {
            let (doc, bytes) =
                captions::load(&source.root, file, media.source_id(), &source.language)
                    .map_err(|_| StepError::Invalid("source", "Invalid paired WebVTT"))?;
            if blake3::hash(&bytes).to_hex().as_str() != digest {
                return Err(StepError::Invalid(
                    "source",
                    "Subtitle snapshot or interval mismatch",
                ));
            }
            Some(doc)
        } else {
            self.tools
                .media
                .subtitles(&media, &info, self.cancel.clone())
                .await
                .map_err(|_| {
                    StepError::Invalid(
                        "source",
                        "Could not select or decode embedded subtitles; supply a paired WebVTT",
                    )
                })?
                .map(|bytes| {
                    captions::parse(bytes, media.source_id(), &source.language).map(|(doc, _)| doc)
                })
                .transpose()
                .map_err(|_| StepError::Invalid("source", "Invalid embedded subtitles"))?
        };
        let mut transcript = if let Some(doc) = subtitles {
            if doc["segments"]
                .as_array()
                .unwrap()
                .iter()
                .any(|s| s["end_ms"].as_u64().unwrap() > duration)
            {
                return Err(StepError::Invalid(
                    "source",
                    "Subtitle interval exceeds source duration",
                ));
            }
            doc
        } else {
            let mut spans = Vec::new();
            let mut size = 0;
            for start in (0..duration).step_by(60_000) {
                self.boundary("audio")?;
                let window = MediaWindow::new(start, (duration - start).min(60_000))
                    .expect("bounded window");
                let pcm = self
                    .tools
                    .media
                    .extract_pcm(
                        &media,
                        &info,
                        source.audio_stream,
                        window,
                        Some(self.cancel.clone()),
                    )
                    .await
                    .map_err(|_| StepError::Invalid("media", "Audio extraction failed"))?;
                let length = pcm.duration_ms();
                let wav = pcm.into_wav();
                let dir = tempfile::tempdir_in(&self.tools.scratch).map_err(StorageError::from)?;
                std::fs::create_dir(dir.path().join("audio")).map_err(StorageError::from)?;
                std::fs::write(dir.path().join("audio/input.wav"), &wav)
                    .map_err(StorageError::from)?;
                self.boundary("asr")?;
                let clip = cpu_transcribe(
                    &self.tools.python,
                    &self.tools.worker.join("main.py"),
                    CpuTranscription {
                        model_root: &self.tools.models,
                        artifact_root: dir.path(),
                        video_id: &video_id,
                        task_id: &task_id,
                        language: &source.language,
                        content_hash: blake3::hash(&wav),
                        size_bytes: wav.len() as u64,
                    },
                    Some(self.cancel.clone()),
                )
                .await
                .map_err(|_| StepError::Invalid("inference", "Audio transcription failed"))?;
                for mut segment in clip["segments"]
                    .as_array()
                    .expect("validated transcript")
                    .iter()
                    .cloned()
                {
                    let (a, b) = (
                        segment["start_ms"].as_f64().unwrap() as u64,
                        segment["end_ms"].as_f64().unwrap() as u64,
                    );
                    if b > length {
                        return Err(StepError::Invalid(
                            "inference",
                            "ASR interval exceeds decoded audio",
                        ));
                    }
                    segment["start_ms"] = json!(start + a);
                    segment["end_ms"] = json!(start + b);
                    segment["evidence_id"] = json!(format!("asr_{}", spans.len() + 1));
                    size += serde_json::to_vec(&segment).unwrap().len();
                    if size > MAX_INPUT_BYTES {
                        return Err(StepError::Invalid("inference", "Transcript exceeds budget"));
                    }
                    spans.push(segment);
                }
            }
            json!({"protocol_version":"0.1.0","task_id":task_id,"video_id":video_id,"language":source.language,"segments":spans})
        };
        if !crate::contracts::valid_transcript(&transcript) {
            return Err(StepError::Invalid(
                "validation",
                "Invalid source transcript",
            ));
        }
        if mode != Mode::Fast {
            let budget = if mode == Mode::Deep { 64 } else { 32 };
            let windows = duration.div_ceil(60_000);
            let samples = windows.min(budget);
            let spans = transcript["segments"].as_array_mut().unwrap();
            for i in 0..samples {
                self.boundary("keyframe")?;
                let start = if samples == 1 {
                    0
                } else {
                    i * (windows - 1) / (samples - 1) * 60_000
                };
                let window = MediaWindow::new(start, (duration - start).min(60_000))
                    .expect("bounded window");
                let frames = self
                    .tools
                    .media
                    .keyframes(
                        &media,
                        &info,
                        source.video_stream,
                        window,
                        Some(self.cancel.clone()),
                    )
                    .await
                    .map_err(|_| StepError::Invalid("media", "Keyframe extraction failed"))?;
                let allowance = (budget / samples + u64::from(i < budget % samples)) as usize;
                let count = allowance.min(frames.len());
                let selected: Vec<_> = (0..count)
                    .map(|n| &frames[n * (frames.len() - 1) / (count - 1).max(1)])
                    .collect();
                for batch in selected.chunks(4) {
                    self.boundary("ocr")?;
                    let results = ocr(self.tools, batch, mode, self.cancel.clone()).await?;
                    for (frame, lines) in batch.iter().zip(results) {
                        for (index, text) in lines.into_iter().enumerate() {
                            spans.push(json!({"evidence_id":format!("{}_{}",frame.evidence_id,index),"start_ms":frame.timestamp_ms,
                            "end_ms":(frame.timestamp_ms+1).min(duration),"origin":"ocr","confidence":null,"text":text}));
                        }
                    }
                }
            }
            spans.sort_by_key(|s| s["start_ms"].as_u64().unwrap_or(0));
        }
        self.boundary("align")?;
        if serde_json::to_vec(&transcript).unwrap().len() > MAX_INPUT_BYTES {
            return Err(StepError::Invalid("validation", "Evidence exceeds budget"));
        }
        let mut context = Context::from_evidence(&transcript)
            .map_err(|_| StepError::Invalid("validation", "No usable evidence"))?;
        context.0["task_id"] = json!(task_id);
        self.boundary("summarize")?;
        let result = MockProvider
            .generate(&context)
            .await
            .map_err(|_| StepError::Invalid("provider", "Provider failed"))?;
        self.boundary("validate")?;
        checked_document(&result, context.as_json())
            .map_err(|_| StepError::Invalid("validation", "Invalid knowledge result"))?;
        self.db.publish_pipeline(self.ticket, &context, &result)?;
        Ok(())
    }
}

async fn ocr(
    tools: &Tools,
    frames: &[&crate::media::Frame],
    mode: Mode,
    cancel: watch::Receiver<bool>,
) -> Result<Vec<Vec<String>>, StepError> {
    let dir = tempfile::tempdir_in(&tools.scratch).map_err(StorageError::from)?;
    let mut args = vec![
        "-I".into(),
        tools.worker.join("pipeline_ocr.py").into(),
        "--batch".into(),
        tools.models.as_os_str().into(),
        mode.name().into(),
    ];
    for (index, frame) in frames.iter().enumerate() {
        let path = dir.path().join(format!("{index}.rgb"));
        std::fs::write(&path, &frame.rgb).map_err(StorageError::from)?;
        args.push(path.into());
    }
    let output = crate::media::runner::capture_input(
        &tools.python,
        args,
        (16 * 1024 + 32) * frames.len(),
        Some(cancel),
        crate::media::runner::OutputDeadline::Records {
            per_record: std::time::Duration::from_secs(60),
            count: frames.len() as u32,
        },
        &[],
    )
    .await
    .map_err(|_| StepError::Invalid("inference", "OCR worker failed"))?;
    decode_ocr(&output.stdout, frames.len())
}

fn decode_ocr(bytes: &[u8], count: usize) -> Result<Vec<Vec<String>>, StepError> {
    let invalid = || StepError::Invalid("inference", "Invalid OCR frame response");
    let body = bytes.strip_suffix(b"\n").ok_or_else(invalid)?;
    let mut results = Vec::with_capacity(count);
    for row in body.split(|b| *b == b'\n') {
        if results.len() == count || row.len() > 16 * 1024 + 32 {
            return Err(invalid());
        }
        let (index, lines): (usize, Vec<String>) =
            serde_json::from_slice(row).map_err(|_| invalid())?;
        if index != results.len()
            || lines.len() > 32
            || lines.iter().any(|s| s.trim().is_empty() || s.len() > 2048)
        {
            return Err(invalid());
        }
        results.push(lines);
    }
    if results.len() != count {
        return Err(invalid());
    }
    Ok(results)
}

/// Run one durable job. Every attempt revalidates the original content before publication.
pub async fn execute(
    db: &mut TaskStore,
    id: i64,
    tools: &Tools,
    cancel: watch::Receiver<bool>,
) -> Result<TaskState, StorageError> {
    let (ticket, source, mode) = db.begin_pipeline(id)?;
    let mut run = Run {
        db,
        ticket: &ticket,
        id,
        tools,
        cancel,
    };
    match run.process(source, mode).await {
        Ok(()) | Err(StepError::Stopped) => {}
        Err(StepError::Invalid(code, message)) => db.fail_pipeline(&ticket, code, message)?,
        Err(StepError::Storage(_)) => {
            db.fail_pipeline(&ticket, "storage", "Task storage failed")?;
        }
    }
    Ok(db.task(id)?.state)
}

#[cfg(test)]
mod tests {
    use super::decode_ocr;

    #[test]
    fn ocr_results_preserve_empty_frames_and_require_exact_source_order() {
        let output = b"[0,[]]\n[1,[\"second\"]]\n";
        assert_eq!(
            decode_ocr(output, 2).unwrap(),
            [Vec::<String>::new(), vec!["second".into()]]
        );
        for invalid in [
            b"[0,[]]\n".as_slice(),
            b"[1,[]]\n[0,[]]\n",
            b"[0,[]]\n[0,[]]\n",
            b"[0,[]]\n[1,[]]",
            b"[0,[]]\n[1,[]]\n[2,[]]\n",
        ] {
            assert!(decode_ocr(invalid, 2).is_err());
        }
    }
}
