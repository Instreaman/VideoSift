//! Bounded local-media operations. Rust owns authorization, process lifetime and timestamps.

mod continuity;
mod frames;
pub(crate) mod observations;
pub(crate) mod runner;
#[path = "media/reader_visual.rs"]
pub mod visual;

use std::collections::HashSet;
use std::ffi::{OsStr, OsString};
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use serde::Deserialize;
use tokio::sync::watch;

use crate::local_file::{LocalFileError, open_authorized};
use crate::process::ProcessError;

pub use frames::{FRAME_HEIGHT, FRAME_WIDTH, Frame};

pub(crate) const MAX_SOURCE: u64 = 512 * 1024 * 1024;
const MAX_CLIP_MS: u64 = 60_000;
const MAX_TIMESTAMP_MS: u64 = 86_400_000;
const PCM_SAMPLES_PER_MS: u64 = 16;
const FORMATS: &str = "mov,matroska,webm,avi,wav,mpegts,flac,mp3,ogg";

#[derive(Debug, thiserror::Error)]
pub enum MediaError {
    #[error(transparent)]
    Source(#[from] LocalFileError),
    #[error(transparent)]
    Process(#[from] ProcessError),
    #[error("Media staging failed ({0})")]
    Staging(io::ErrorKind),
    #[error("Media exceeds the staging size budget")]
    InputLimit,
    #[error("Media tool output exceeded its budget")]
    OutputLimit,
    #[error("Media operation cancelled")]
    Cancelled,
    #[error("Media operation timed out")]
    Timeout,
    #[error("Media tool could not process the input")]
    ToolFailed,
    #[error("Media tool returned invalid output")]
    InvalidOutput,
    #[error("No stream of the requested kind")]
    NoStream,
    #[error("Select a stream index explicitly")]
    SelectStream,
    #[error("Selected stream does not match the input")]
    InvalidStream,
    #[error("Invalid media time window")]
    InvalidWindow,
}

fn staging(error: io::Error) -> MediaError {
    MediaError::Staging(error.kind())
}

/// Holds a seekable copy of an authorized file in a caller-owned scratch directory.
/// The scratch directory must be private, stable and writable only by trusted code.
pub struct StagedMedia {
    directory: tempfile::TempDir,
    source_id: blake3::Hash,
}

impl StagedMedia {
    pub async fn open(
        root: &Path,
        input: &Path,
        scratch: &Path,
        cancellation: Option<&watch::Receiver<bool>>,
    ) -> Result<Self, MediaError> {
        if !scratch.is_absolute() {
            return Err(MediaError::Staging(io::ErrorKind::InvalidInput));
        }
        let (root, input, scratch) = (root.to_owned(), input.to_owned(), scratch.to_owned());
        let cancellation = cancellation.cloned();
        tokio::task::spawn_blocking(move || {
            if cancellation
                .as_ref()
                .is_some_and(|receiver| *receiver.borrow())
            {
                return Err(MediaError::Cancelled);
            }
            let mut input = open_authorized(&root, &input)?;
            let before = input.metadata().map_err(LocalFileError::from)?;
            let length = before.len();
            if length == 0 {
                return Err(LocalFileError::Empty.into());
            }
            if length > MAX_SOURCE {
                return Err(MediaError::InputLimit);
            }
            let directory = tempfile::tempdir_in(scratch).map_err(staging)?;
            let mut output =
                std::fs::File::create(directory.path().join("media")).map_err(staging)?;
            let mut hash = blake3::Hasher::new();
            let mut remaining = length;
            let mut buffer = vec![0; 64 * 1024];
            while remaining != 0 {
                if cancellation
                    .as_ref()
                    .is_some_and(|receiver| *receiver.borrow())
                {
                    return Err(MediaError::Cancelled);
                }
                let limit = remaining.min(buffer.len() as u64) as usize;
                let count = input
                    .read(&mut buffer[..limit])
                    .map_err(LocalFileError::from)?;
                if count == 0 {
                    return Err(LocalFileError::Changed.into());
                }
                remaining -= count as u64;
                let bytes = &buffer[..count];
                hash.update(bytes);
                output.write_all(bytes).map_err(staging)?;
            }
            let after = input.metadata().map_err(LocalFileError::from)?;
            if length != after.len()
                || before.modified().map_err(LocalFileError::from)?
                    != after.modified().map_err(LocalFileError::from)?
            {
                return Err(LocalFileError::Changed.into());
            }
            if cancellation
                .as_ref()
                .is_some_and(|receiver| *receiver.borrow())
            {
                return Err(MediaError::Cancelled);
            }
            Ok(Self {
                directory,
                source_id: hash.finalize(),
            })
        })
        .await
        .map_err(|_| MediaError::Staging(io::ErrorKind::Other))?
    }

    pub fn source_id(&self) -> blake3::Hash {
        self.source_id
    }

    pub(crate) fn source_sha256(&self) -> Result<String, MediaError> {
        std::fs::File::open(self.path())
            .and_then(observations::sha256)
            .map_err(|e| MediaError::Staging(e.kind()))
    }

    fn path(&self) -> PathBuf {
        self.directory.path().join("media")
    }

    /// Publish the verified snapshot without overwriting an existing user file.
    pub(crate) fn publish_replay(&self, parent: &Path, name: &str) -> Result<(), MediaError> {
        let mut temp = tempfile::NamedTempFile::new_in(parent).map_err(staging)?;
        let mut input = std::fs::File::open(self.path()).map_err(staging)?;
        std::io::copy(&mut input, temp.as_file_mut()).map_err(staging)?;
        temp.as_file().sync_all().map_err(staging)?;
        match temp.persist_noclobber(parent.join(name)) {
            Ok(_) => Ok(()),
            Err(e) if e.error.kind() == io::ErrorKind::AlreadyExists => {
                let existing = open_authorized(parent, Path::new(name))?;
                if blake3::Hasher::new()
                    .update_reader(existing)
                    .map_err(staging)?
                    .finalize()
                    == self.source_id
                {
                    Ok(())
                } else {
                    Err(MediaError::InvalidOutput)
                }
            }
            Err(e) => Err(staging(e.error)),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum StreamKind {
    Audio,
    Video,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MediaStream {
    pub index: u32,
    pub kind: StreamKind,
    pub codec: String,
}

#[derive(Debug, Clone)]
pub struct MediaInfo {
    pub(crate) observation_duration_ms: Option<u64>,
    subtitles: Vec<u32>,
    pub duration_ms: Option<u64>,
    pub streams: Vec<MediaStream>,
    source_id: blake3::Hash,
}

impl MediaInfo {
    pub fn select(&self, kind: StreamKind, index: Option<u32>) -> Result<u32, MediaError> {
        let mut matches = self.streams.iter().filter(|stream| stream.kind == kind);
        if let Some(index) = index {
            return matches
                .any(|stream| stream.index == index)
                .then_some(index)
                .ok_or(MediaError::InvalidStream);
        }
        let first = matches.next().ok_or(MediaError::NoStream)?;
        if matches.next().is_some() {
            return Err(MediaError::SelectStream);
        }
        Ok(first.index)
    }
}

#[derive(Debug, Clone, Copy)]
pub struct MediaWindow {
    start_ms: u64,
    duration_ms: u64,
}

impl MediaWindow {
    pub fn new(start_ms: u64, duration_ms: u64) -> Result<Self, MediaError> {
        if !(1..=MAX_CLIP_MS).contains(&duration_ms) || start_ms > MAX_TIMESTAMP_MS - duration_ms {
            return Err(MediaError::InvalidWindow);
        }
        Ok(Self {
            start_ms,
            duration_ms,
        })
    }

    fn end_ms(self) -> u64 {
        self.start_ms + self.duration_ms
    }
}

pub struct PcmClip {
    start_ms: u64,
    pcm: Vec<u8>,
}

impl PcmClip {
    pub fn duration_ms(&self) -> u64 {
        self.pcm.len() as u64 / (PCM_SAMPLES_PER_MS * 2)
    }

    /// Map a clip-relative half-open Worker span back to the source timeline.
    pub fn media_span(&self, start_ms: u64, end_ms: u64) -> Result<(u64, u64), MediaError> {
        if start_ms >= end_ms || end_ms > self.duration_ms() {
            return Err(MediaError::InvalidWindow);
        }
        Ok((self.start_ms + start_ms, self.start_ms + end_ms))
    }

    pub fn into_wav(self) -> Vec<u8> {
        let bytes = self.pcm.len() as u32;
        let mut file = Vec::with_capacity(self.pcm.len() + 44);
        file.extend_from_slice(b"RIFF");
        file.extend_from_slice(&(bytes + 36).to_le_bytes());
        file.extend_from_slice(b"WAVEfmt \x10\0\0\0\x01\0\x01\0");
        file.extend_from_slice(&16000u32.to_le_bytes());
        file.extend_from_slice(&32000u32.to_le_bytes());
        file.extend_from_slice(b"\x02\0\x10\0data");
        file.extend_from_slice(&bytes.to_le_bytes());
        file.extend(self.pcm);
        file
    }
}

/// Absolute paths to trusted, caller-supplied FFmpeg executables.
pub struct MediaTools {
    ffmpeg: PathBuf,
    ffprobe: PathBuf,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Decoder {
    Cpu,
    Qsv,
    D3d11va,
}

impl MediaTools {
    pub(crate) async fn subtitle_bytes(
        &self,
        media: &StagedMedia,
        track: u32,
        cancel: Option<watch::Receiver<bool>>,
    ) -> Result<Vec<u8>, MediaError> {
        let mut args = ffmpeg_input(media, "error", Decoder::Cpu);
        args.extend(strings([
            "-map",
            &format!("0:{track}"),
            "-c:s",
            "webvtt",
            "-f",
            "webvtt",
            "pipe:1",
        ]));
        Ok(runner::capture_input(
            &self.ffmpeg,
            args,
            1024 * 1024,
            cancel,
            Duration::from_secs(180),
            &[],
        )
        .await?
        .stdout)
    }

    pub(crate) async fn subtitles(
        &self,
        media: &StagedMedia,
        info: &MediaInfo,
        cancel: watch::Receiver<bool>,
    ) -> Result<Option<Vec<u8>>, MediaError> {
        match info.subtitles.as_slice() {
            [] => Ok(None),
            [track] => self
                .subtitle_bytes(media, *track, Some(cancel))
                .await
                .map(Some),
            _ => Err(MediaError::SelectStream),
        }
    }

    pub fn new(ffmpeg: PathBuf, ffprobe: PathBuf) -> Result<Self, MediaError> {
        if !ffmpeg.is_absolute() || !ffprobe.is_absolute() {
            return Err(ProcessError::InvalidProgram.into());
        }
        Ok(Self { ffmpeg, ffprobe })
    }

    pub async fn probe(
        &self,
        input: &StagedMedia,
        cancel: Option<watch::Receiver<bool>>,
    ) -> Result<MediaInfo, MediaError> {
        let mut args = strings([
            "-v",
            "error",
            "-max_alloc",
            "67108864",
            "-of",
            "json",
            "-show_entries",
            "format=duration:stream=index,codec_type,codec_name:stream_disposition=attached_pic",
        ]);
        args.extend(input_options());
        args.push(input.path().into());
        let output = runner::capture(&self.ffprobe, args, 256 * 1024, cancel).await?;
        parse_probe(&output.stdout, input.source_id)
    }

    pub async fn extract_pcm(
        &self,
        input: &StagedMedia,
        info: &MediaInfo,
        stream: Option<u32>,
        window: MediaWindow,
        cancel: Option<watch::Receiver<bool>>,
    ) -> Result<PcmClip, MediaError> {
        ensure_source(input, info, window)?;
        let index = info.select(StreamKind::Audio, stream)?;
        let start = seconds(window.start_ms);
        let end = seconds(window.end_ms());
        let samples = window.duration_ms * PCM_SAMPLES_PER_MS;
        let filter = format!(
            "atrim=start={start}:end={end},asetpts=PTS-{start}/TB,aresample=16000:async=1:first_pts=0,atrim=end_sample={samples}"
        );
        let mut args = ffmpeg_input(input, "error", Decoder::Cpu);
        args.extend(strings([
            "-map",
            &format!("0:{index}"),
            "-af",
            &filter,
            "-t",
            &seconds(window.duration_ms),
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "s16le",
            "pipe:1",
        ]));
        let output = runner::capture(&self.ffmpeg, args, samples as usize * 2, cancel).await?;
        if output.stdout.is_empty() || !output.stdout.len().is_multiple_of(2) {
            return Err(MediaError::InvalidOutput);
        }
        Ok(PcmClip {
            start_ms: window.start_ms,
            pcm: output.stdout,
        })
    }

    pub async fn keyframes(
        &self,
        input: &StagedMedia,
        info: &MediaInfo,
        stream: Option<u32>,
        window: MediaWindow,
        cancel: Option<watch::Receiver<bool>>,
    ) -> Result<Vec<Frame>, MediaError> {
        ensure_source(input, info, window)?;
        let index = info.select(StreamKind::Video, stream)?;
        let filter = frames::filter(window);
        let mut args = ffmpeg_input(input, "info", Decoder::Cpu);
        args.extend(strings([
            "-map",
            &format!("0:{index}"),
            "-an",
            "-vf",
            &filter,
            "-fps_mode",
            "passthrough",
            "-c:v",
            "rawvideo",
            "-threads",
            "1",
            "-frames:v",
            "120",
            "-f",
            "rawvideo",
            "pipe:1",
        ]));
        let output = runner::capture(&self.ffmpeg, args, frames::FRAME_BYTES * 120, cancel).await?;
        frames::select(output, window, input.source_id)
    }

    /// List accelerators compiled into the selected binary. This does not prove device availability.
    pub async fn accelerators(&self) -> Result<Vec<String>, MediaError> {
        let output = runner::capture(
            &self.ffmpeg,
            strings(["-hide_banner", "-hwaccels"]),
            4096,
            None,
        )
        .await?;
        let text = std::str::from_utf8(&output.stdout).map_err(|_| MediaError::InvalidOutput)?;
        Ok(text
            .lines()
            .filter(|line| matches!(*line, "qsv" | "d3d11va"))
            .map(str::to_owned)
            .collect())
    }

    /// Decode the same video/window to the null muxer with the explicitly selected decoder.
    pub async fn measure_decode(
        &self,
        input: &StagedMedia,
        info: &MediaInfo,
        stream: Option<u32>,
        window: MediaWindow,
        decoder: Decoder,
        cancel: Option<watch::Receiver<bool>>,
    ) -> Result<Duration, MediaError> {
        ensure_source(input, info, window)?;
        let index = info.select(StreamKind::Video, stream)?;
        let mut args = ffmpeg_input(input, "error", decoder);
        args.extend(strings([
            "-map",
            &format!("0:{index}"),
            "-an",
            "-ss",
            &seconds(window.start_ms),
            "-t",
            &seconds(window.duration_ms),
            "-abort_on",
            "empty_output",
            "-f",
            "null",
            "pipe:1",
        ]));
        let start = Instant::now();
        runner::capture(&self.ffmpeg, args, 0, cancel).await?;
        Ok(start.elapsed())
    }
}

fn ensure_source(
    input: &StagedMedia,
    info: &MediaInfo,
    window: MediaWindow,
) -> Result<(), MediaError> {
    if info.source_id != input.source_id {
        return Err(MediaError::InvalidStream);
    }
    if info
        .duration_ms
        .is_some_and(|duration| window.start_ms >= duration)
    {
        return Err(MediaError::InvalidWindow);
    }
    Ok(())
}

fn seconds(ms: u64) -> String {
    format!("{}.{:03}", ms / 1000, ms % 1000)
}

fn strings<S: AsRef<OsStr>, const N: usize>(args: [S; N]) -> Vec<OsString> {
    args.into_iter()
        .map(|arg| arg.as_ref().to_owned())
        .collect()
}

fn input_options() -> Vec<OsString> {
    strings([
        "-protocol_whitelist",
        "file",
        "-format_whitelist",
        FORMATS,
        "-probesize",
        "8388608",
        "-analyzeduration",
        "5000000",
    ])
}

fn ffmpeg_input(input: &StagedMedia, level: &str, decoder: Decoder) -> Vec<OsString> {
    ffmpeg_input_at(input, level, decoder, None)
}

fn ffmpeg_input_at(
    input: &StagedMedia,
    level: &str,
    decoder: Decoder,
    seek_ms: Option<u64>,
) -> Vec<OsString> {
    let mut args = strings([
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        level,
        "-xerror",
        "-max_alloc",
        "67108864",
        "-filter_threads",
        "1",
        "-copyts",
        "-start_at_zero",
        "-threads",
        "2",
        "-hwaccel",
        match decoder {
            Decoder::Cpu => "none",
            Decoder::Qsv => "qsv",
            Decoder::D3d11va => "d3d11va",
        },
    ]);
    // Require hardware surfaces so an available software decoder cannot make
    // a failed hardware initialization look like a successful benchmark.
    if let Some(format) = match decoder {
        Decoder::Cpu => None,
        Decoder::Qsv => Some("qsv"),
        Decoder::D3d11va => Some("d3d11"),
    } {
        args.extend(strings(["-hwaccel_output_format", format]));
    }
    args.extend(input_options());
    if let Some(ms) = seek_ms {
        args.extend(strings(["-ss", &seconds(ms)]));
    }
    args.push("-i".into());
    args.push(input.path().into());
    args
}

#[derive(Deserialize)]
struct ProbeOutput {
    streams: Vec<ProbeStream>,
    format: ProbeFormat,
}

#[derive(Deserialize)]
struct ProbeFormat {
    duration: Option<String>,
}

#[derive(Deserialize)]
struct ProbeStream {
    index: u32,
    codec_type: Option<String>,
    codec_name: Option<String>,
    disposition: Option<ProbeDisposition>,
}

#[derive(Deserialize)]
struct ProbeDisposition {
    attached_pic: Option<u32>,
}

fn parse_probe(raw: &[u8], source_id: blake3::Hash) -> Result<MediaInfo, MediaError> {
    let data: ProbeOutput = serde_json::from_slice(raw).map_err(|_| MediaError::InvalidOutput)?;
    let duration_ms = data
        .format
        .duration
        .as_deref()
        .filter(|duration| *duration != "N/A")
        .map(|duration| {
            let number = duration
                .parse::<f64>()
                .map_err(|_| MediaError::InvalidOutput)?
                * 1000.0;
            (0.0..=MAX_TIMESTAMP_MS as f64)
                .contains(&number)
                .then_some(number)
                .ok_or(MediaError::InvalidOutput)
        })
        .transpose()?;
    let mut streams = Vec::new();
    let mut subtitles = Vec::new();
    let mut indexes = HashSet::new();
    for stream in data.streams {
        if !indexes.insert(stream.index) {
            return Err(MediaError::InvalidOutput);
        }
        let kind = match stream.codec_type.as_deref() {
            Some("subtitle") => {
                subtitles.push(stream.index);
                continue;
            }
            Some("audio") => StreamKind::Audio,
            Some("video") if stream.disposition.and_then(|entry| entry.attached_pic) != Some(1) => {
                StreamKind::Video
            }
            _ => continue,
        };
        let codec = stream
            .codec_name
            .filter(|value| {
                !value.is_empty()
                    && value.len() <= 64
                    && value
                        .bytes()
                        .all(|b| b.is_ascii_alphanumeric() || b == b'_')
            })
            .ok_or(MediaError::InvalidOutput)?;
        streams.push(MediaStream {
            index: stream.index,
            kind,
            codec,
        });
    }
    Ok(MediaInfo {
        observation_duration_ms: duration_ms.map(|n| n.floor() as u64),
        subtitles,
        duration_ms: duration_ms.map(|n| n.ceil() as u64),
        streams,
        source_id,
    })
}
