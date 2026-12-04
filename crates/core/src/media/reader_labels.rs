//! Re-read a bounded number of local screen labels from their original frames.
use super::boards::jpeg_len;
use super::{capture_input, sha256};
use crate::media::{
    Decoder, MediaError, MediaInfo, MediaTools, StagedMedia, StreamKind, ffmpeg_input_at, staging,
    strings,
};
use serde_json::{Value, json};
use std::collections::HashSet;
use std::fs;
use std::path::Path;
use std::time::Duration;

pub struct LabelConfig<'a> {
    pub python: &'a Path,
    pub worker_dir: &'a Path,
    pub models: &'a Path,
    pub scratch: &'a Path,
}

impl MediaTools {
    pub async fn reader_labels(
        &self,
        media: &StagedMedia,
        info: &MediaInfo,
        stream: u32,
        targets: &[u64],
        cfg: &LabelConfig<'_>,
    ) -> Result<Vec<Value>, MediaError> {
        if !(1..=4).contains(&targets.len())
            || targets.iter().collect::<HashSet<_>>().len() != targets.len()
            || media.source_id() != info.source_id
            || [cfg.python, cfg.worker_dir, cfg.models, cfg.scratch]
                .iter()
                .any(|p| !p.is_absolute())
        {
            return Err(MediaError::InvalidOutput);
        }
        let stream = info.select(StreamKind::Video, Some(stream))?;
        let clock = self.packet_clock(media, stream).await?;
        let directory = cfg.scratch.join("labels");
        fs::create_dir_all(&directory).map_err(staging)?;
        let mut rows = Vec::new();
        for &at in targets {
            if at >= info.duration_ms.ok_or(MediaError::InvalidWindow)? {
                return Err(MediaError::InvalidWindow);
            }
            let mut args =
                ffmpeg_input_at(media, "info", Decoder::Cpu, Some(at.saturating_sub(350)));
            args.insert(0, "-nostats".into());
            let low = at as f64 / 1000. - 0.00055;
            args.extend(strings([
                "-map",
                &format!("0:{stream}"),
                "-an",
                "-vf",
                &format!(
                    "select=gte(t\\,{low:.6}),trim=end_frame=1,settb=1/1000000,showinfo=checksum=0"
                ),
                "-frames:v",
                "1",
                "-threads",
                "1",
                "-q:v",
                "3",
                "-f",
                "image2pipe",
                "-c:v",
                "mjpeg",
                "pipe:1",
            ]));
            let out = capture_input(
                &self.ffmpeg,
                args,
                8 * 1024 * 1024,
                None,
                Duration::from_secs(25),
                &[],
            )
            .await?;
            let log = String::from_utf8_lossy(&out.stderr);
            let mut pts = log
                .lines()
                .filter(|s| s.starts_with("[Parsed_showinfo_"))
                .filter_map(|s| s.split_once(" pts:"))
                .map(|(_, v)| {
                    v.split_whitespace()
                        .next()
                        .and_then(|n| n.parse::<u64>().ok())
                });
            let us = pts.next().flatten().ok_or(MediaError::InvalidOutput)?;
            let target = at * 1000;
            if pts.next().is_some()
                || us + 560 < target
                || us + 560 >= target + 120_000
                || jpeg_len(&out.stdout) != Some(out.stdout.len())
            {
                return Err(MediaError::InvalidOutput);
            }
            let ts = (us as f64 / 1000.).round_ties_even() as u64;
            let end = clock.get(&ts).ok_or(MediaError::InvalidOutput)?;
            let hash = sha256(out.stdout.as_slice()).map_err(staging)?;
            fs::write(directory.join(format!("{hash}.jpg")), &out.stdout).map_err(staging)?;
            rows.push(json!({"target_ms":at,"pts_ms":ts,"end_ms":end,"frame_sha256":hash}));
        }
        let args = vec![
            "-I".into(),
            "-B".into(),
            cfg.worker_dir.join("reader_labels_job.py").into(),
            directory.into(),
            cfg.models.as_os_str().into(),
        ];
        let req = serde_json::to_vec(&rows).map_err(|_| MediaError::InvalidOutput)?;
        let out = capture_input(
            cfg.python,
            args,
            64 * 1024,
            None,
            Duration::from_secs(120),
            &req,
        )
        .await?;
        let labels: Vec<Vec<String>> =
            serde_json::from_slice(&out.stdout).map_err(|_| MediaError::InvalidOutput)?;
        if labels.len() != rows.len() {
            return Err(MediaError::InvalidOutput);
        }
        for (row, text) in rows.iter_mut().zip(labels) {
            if text.len() > 256 || text.iter().any(|line| line.len() > 4096) {
                return Err(MediaError::InvalidOutput);
            }
            row["text"] = json!(text);
        }
        Ok(rows)
    }
}
