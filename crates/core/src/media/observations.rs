//! Private input artifacts for the fixed local speech recognizer.
use super::{
    Decoder, MediaError, MediaInfo, MediaTools, StagedMedia, StreamKind, ffmpeg_input, runner,
    strings,
};
use ring::digest::{Context, SHA256};
use serde_json::{Value, json};
use std::fs;
use std::io::{self, Read};
use std::path::Path;
use std::time::Duration;

pub(crate) use super::runner::capture_input;

fn screen_times(log: &str, duration: u64) -> Result<Vec<u64>, MediaError> {
    let mut times = Vec::new();
    for line in log
        .split(['\r', '\n'])
        .filter(|l| l.starts_with("[Parsed_showinfo_"))
    {
        if let Some((_, s)) = line.split_once("pts_time:") {
            let t = s
                .split_whitespace()
                .next()
                .and_then(|v| v.parse::<f64>().ok())
                .ok_or(MediaError::InvalidOutput)?;
            if !t.is_finite() || t < 0. || t * 1000. > duration as f64 {
                return Err(MediaError::InvalidOutput);
            }
            let ms = (t * 1000.).round() as u64;
            if times.last().is_some_and(|&last| last >= ms) {
                return Err(MediaError::InvalidOutput);
            }
            times.push(ms);
        }
    }
    if times.is_empty() {
        return Err(MediaError::InvalidOutput);
    }
    Ok(times)
}

pub(crate) fn sha256(mut input: impl Read) -> io::Result<String> {
    let mut hash = Context::new(&SHA256);
    let mut buffer = [0; 64 * 1024];
    loop {
        let count = input.read(&mut buffer)?;
        if count == 0 {
            break;
        }
        hash.update(&buffer[..count]);
    }
    Ok(hash
        .finish()
        .as_ref()
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect())
}

impl MediaTools {
    pub(crate) async fn speech_input(
        &self,
        media: &StagedMedia,
        info: &MediaInfo,
        video: u32,
        audio: Option<u32>,
        directory: &Path,
    ) -> Result<Value, MediaError> {
        let duration = info
            .observation_duration_ms
            .filter(|n| (1..=3_600_000).contains(n))
            .ok_or(MediaError::InputLimit)?;
        let audio = info.select(StreamKind::Audio, audio)?;
        let stage = |e: io::Error| MediaError::Staging(e.kind());
        let digest = |name: &Path| fs::File::open(name).and_then(sha256).map_err(stage);
        let pcm = directory.join("audio.s16le");
        let max = (duration + 1000) * 32;
        let mut args = ffmpeg_input(media, "error", Decoder::Cpu);
        args.extend(strings([
            "-map",
            &format!("0:{audio}"),
            "-vn",
            "-ar",
            "16000",
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            "-f",
            "s16le",
            "-fs",
            &(max + 4096).to_string(),
        ]));
        args.push(pcm.as_os_str().into());
        runner::capture_input(
            &self.ffmpeg,
            args,
            1024,
            None,
            Duration::from_secs(180),
            &[],
        )
        .await?;
        let size = fs::metadata(&pcm).map_err(stage)?.len();
        if size == 0 || size > max || size % 2 != 0 {
            return Err(MediaError::OutputLimit);
        }
        let embedded = if let Some(track) = info.first_subtitle {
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
            runner::capture_input(
                &self.ffmpeg,
                args,
                1024 * 1024,
                None,
                Duration::from_secs(180),
                &[],
            )
            .await?
            .stdout
        } else {
            Vec::new()
        };
        fs::write(directory.join("embedded.vtt"), &embedded).map_err(stage)?;
        let frames = directory.join("frames");
        fs::create_dir(&frames).map_err(stage)?;
        let mut args = ffmpeg_input(media, "info", Decoder::Cpu);
        args.insert(0, "-nostats".into());
        args.extend(strings([
            "-map",
            &format!("0:{video}"),
            "-an",
            "-vf",
            "select=isnan(prev_selected_t)+gte(t-prev_selected_t\\,8),showinfo=checksum=0",
            "-fps_mode",
            "vfr",
            "-frames:v",
            &(duration / 8000 + 2).to_string(),
            "-threads",
            "1",
            "-q:v",
            "3",
            "-start_number",
            "0",
            "-f",
            "image2",
        ]));
        args.push(frames.join("%05d.jpg").into());
        let log = runner::capture_input(
            &self.ffmpeg,
            args,
            1024,
            None,
            Duration::from_secs(300),
            &[],
        )
        .await?;
        let times = screen_times(&String::from_utf8_lossy(&log.stderr), duration)?;
        let mut total = 0;
        for index in 0..times.len() {
            let size = fs::metadata(frames.join(format!("{index:05}.jpg")))
                .map_err(stage)?
                .len();
            total += size;
            if size == 0 || size > 8 * 1024 * 1024 || total > 128 * 1024 * 1024 {
                return Err(MediaError::OutputLimit);
            }
        }
        if times.len() != fs::read_dir(frames).map_err(stage)?.count() {
            return Err(MediaError::InvalidOutput);
        }
        Ok(
            json!({"mode":"cold","duration_ms":duration,"frame_times_ms":times,
            "video_sha256":digest(&media.path())?,"pcm_sha256":digest(&pcm)?,
            "embedded_sha256":sha256(embedded.as_slice()).map_err(stage)?}),
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn carriage_return_progress_does_not_mask_source_timestamps() {
        let frames = "[Parsed_showinfo_1 @ decoder] n: 0 pts_time:0 fmt:yuv420p\r\nframe=20 fps=25\r[Parsed_showinfo_1 @ decoder] n: 1 pts_time:8.008 fmt:yuv420p\r\n";
        assert_eq!(screen_times(frames, 9000).unwrap(), [0, 8008]);
        assert!(screen_times(frames, 8000).is_err());
        assert!(screen_times(&format!("{frames}{frames}"), 9000).is_err());
    }
}
