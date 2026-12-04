use super::{ReaderError, SpeechConfig};
use crate::local_file::open_authorized;
use crate::media::observations::{capture_input, sha256};
use crate::media::{MediaInfo, MediaTools, StagedMedia, StreamKind};
use serde_json::{Value, json};
use std::io::Read;
use std::path::Path;
use std::time::Duration;

/// The core stages only original-source observations. No historical card or reader is accepted.
pub(super) async fn recover(
    cfg: &SpeechConfig<'_>,
    media: &StagedMedia,
    info: &MediaInfo,
    video: u32,
    tools: &MediaTools,
    scratch: &Path,
    external: &[u8],
) -> Result<Value, ReaderError> {
    if !cfg.python.is_absolute() || !cfg.worker_dir.is_absolute() || !cfg.models.is_absolute() {
        return Err(ReaderError::Evidence);
    }
    let dir = tempfile::tempdir_in(scratch)?;
    let raw = dir.path();
    std::fs::write(raw.join("captions.vtt"), external)?;
    let caption_id = sha256(external)?;
    let mut req = if let Some((cache, digest)) = cfg.cache {
        // Frozen observations used the first video and audio tracks in the original file.
        let audio = info.select(StreamKind::Audio, cfg.audio_stream)?;
        for (kind, selected) in [(StreamKind::Video, video), (StreamKind::Audio, audio)] {
            if info
                .streams
                .iter()
                .find(|s| s.kind == kind)
                .map(|s| s.index)
                != Some(selected)
            {
                return Err(ReaderError::Evidence);
            }
        }
        if digest.len() != 64 || !digest.bytes().all(|b| b.is_ascii_hexdigit()) {
            return Err(ReaderError::Evidence);
        }
        let parent = cache.parent().ok_or(ReaderError::Evidence)?;
        let mut bytes = Vec::new();
        let filename = cache.file_name().ok_or(ReaderError::Evidence)?;
        open_authorized(parent, Path::new(filename))?
            .take(16 * 1024 * 1024 + 1)
            .read_to_end(&mut bytes)?;
        if bytes.len() > 16 * 1024 * 1024 || sha256(bytes.as_slice())? != digest {
            return Err(ReaderError::Evidence);
        }
        std::fs::write(raw.join("observations.json"), bytes)?;
        json!({"mode":"cached","cache_sha256":digest,"duration_ms":info.observation_duration_ms,"video_sha256":media.source_sha256()?})
    } else {
        tools
            .speech_input(media, info, video, cfg.audio_stream, raw)
            .await?
    };
    req["captions_sha256"] = json!(caption_id);
    let args = vec![
        "-I".into(),
        "-B".into(),
        cfg.worker_dir.join("reader_speech_worker.py").into(),
        "--input-dir".into(),
        raw.as_os_str().into(),
        "--model-root".into(),
        cfg.models.as_os_str().into(),
    ];
    let output = capture_input(
        cfg.python,
        args,
        24 * 1024 * 1024,
        None,
        Duration::from_secs(1800),
        &serde_json::to_vec(&req).expect("trusted request"),
    )
    .await?;
    let result: Value =
        serde_json::from_slice(&output.stdout).map_err(|_| ReaderError::Evidence)?;
    if result["video_sha256"] != req["video_sha256"]
        || result["captions_sha256"] != req["captions_sha256"]
    {
        return Err(ReaderError::Evidence);
    }
    let units = result["units"].as_array().ok_or(ReaderError::Evidence)?;
    let cards = result["cards"].as_array().ok_or(ReaderError::Evidence)?;
    if !(1..=32).contains(&cards.len()) || units.len() > 10_000 {
        return Err(ReaderError::Evidence);
    }
    let duration = info.duration_ms.ok_or(ReaderError::Evidence)?;
    for card in cards {
        let segment = &card["segment"];
        let start = segment["start_ms"].as_u64().ok_or(ReaderError::Evidence)?;
        let end = segment["end_ms"].as_u64().ok_or(ReaderError::Evidence)?;
        let quote = segment["text"].as_str().ok_or(ReaderError::Evidence)?;
        if start >= end || end > duration {
            return Err(ReaderError::Evidence);
        }
        let refs = card["source_unit_indices"]
            .as_array()
            .ok_or(ReaderError::Evidence)?;
        if refs.is_empty() {
            return Err(ReaderError::Evidence);
        }
        for index in refs {
            let u = index
                .as_u64()
                .and_then(|i| usize::try_from(i).ok())
                .and_then(|i| units.get(i))
                .ok_or(ReaderError::Evidence)?;
            let a = u["start_ms"].as_u64().ok_or(ReaderError::Evidence)?;
            let b = u["end_ms"].as_u64().ok_or(ReaderError::Evidence)?;
            if !(start <= a && a < b && b <= end)
                || !u["text"]
                    .as_str()
                    .is_some_and(|t| !t.is_empty() && quote.contains(t))
            {
                return Err(ReaderError::Evidence);
            }
        }
    }
    Ok(result)
}
