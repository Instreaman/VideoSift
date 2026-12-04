use super::{capture_input, sha256};
use crate::media::{
    Decoder, MediaError, MediaInfo, MediaTools, StagedMedia, StreamKind, ffmpeg_input, staging,
    strings,
};
use serde::{Deserialize, Serialize};
use std::io::{Read, Write};
use std::{
    collections::{BTreeMap, HashSet},
    fs,
    path::Path,
    time::Duration,
};

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct VisualBoard {
    pub pts_ms: u64,
    pub end_ms: u64,
    pub source_rank: usize,
    pub frame_sha256: String,
    pub video_sha256: String,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SceneFrame {
    pub pts_ms: u64,
    pub end_ms: u64,
    pub source_rank: usize,
    pub frame_sha256: String,
    pub video_sha256: String,
    pub scene_start_ms: u64,
    pub scene_end_ms: u64,
    pub quality: f64,
    pub structure_score: f64,
}

pub(super) fn check_scenes(
    frames: &[SceneFrame],
    slots: &[BoardSlot],
    source: &str,
) -> Result<(), MediaError> {
    let lookup: BTreeMap<_, _> = slots.iter().map(|s| (s.pts_ms, s)).collect();
    if frames.len() > slots.len()
        || frames.iter().enumerate().any(|(i, f)| {
            let valid = |s: &&BoardSlot| s.frame_sha256 == f.frame_sha256 && s.end_ms == f.end_ms;
            f.source_rank != i + 1
                || f.video_sha256 != source
                || !f.quality.is_finite()
                || f.quality < 0.
                || !(0.0..=15.8).contains(&f.structure_score)
                || (i > 0 && frames[i - 1].pts_ms >= f.pts_ms)
                || !(f.scene_start_ms..=f.scene_end_ms).contains(&f.pts_ms)
                || !lookup.contains_key(&f.scene_start_ms)
                || !lookup.contains_key(&f.scene_end_ms)
                || !lookup.get(&f.pts_ms).is_some_and(valid)
        })
    {
        return Err(MediaError::InvalidOutput);
    }
    Ok(())
}

#[derive(Serialize)]
pub(super) struct BoardSlot {
    timestamp_us: u64,
    pub(super) pts_ms: u64,
    end_ms: u64,
    pub(super) frame_sha256: String,
}

// FFmpeg's baseline JPEG encoder emits a single entropy-coded scan. Skip length-prefixed
// headers so metadata bytes cannot be mistaken for an end marker.
pub(super) fn jpeg_len(bytes: &[u8]) -> Option<usize> {
    if !bytes.starts_with(&[0xff, 0xd8]) {
        return None;
    }
    let mut at = 2;
    while bytes.get(at) == Some(&0xff) {
        let marker = *bytes.get(at + 1)?;
        let len = usize::from(u16::from_be_bytes(
            bytes.get(at + 2..at + 4)?.try_into().ok()?,
        ));
        if len < 2 {
            return None;
        }
        at = at.checked_add(2 + len)?;
        if marker == 0xda {
            let rest = bytes.get(at..)?;
            return rest
                .windows(2)
                .position(|pair| pair == [0xff, 0xd9])
                .map(|n| at + n + 2);
        }
    }
    None
}

impl MediaTools {
    /// Re-decode only the requested original packet intervals into numbered, private JPEG slots.
    pub async fn terminal_jpegs(
        &self,
        media: &StagedMedia,
        info: &MediaInfo,
        stream: u32,
        spans: &[[u64; 2]],
        directory: &Path,
    ) -> Result<Vec<String>, MediaError> {
        if !directory.is_absolute() || spans.len() > 256 || media.source_id() != info.source_id {
            return Err(MediaError::InvalidOutput);
        }
        let stream = info.select(StreamKind::Video, Some(stream))?;
        let clock = self.packet_clock(media, stream).await?;
        let mut hashes = Vec::with_capacity(spans.len());
        for &[start, end] in spans {
            if clock.get(&start) != Some(&end) {
                return Err(MediaError::InvalidWindow);
            }
            let mut args = crate::media::ffmpeg_input_at(
                media,
                "info",
                Decoder::Cpu,
                Some(start.saturating_sub(1)),
            );
            args.insert(0, "-nostats".into());
            args.extend(strings(["-map",&format!("0:{stream}"),"-an","-vf",
                &format!("settb=1/1000,trim=start_pts={start}:end_pts={end},trim=end_frame=1,showinfo=checksum=0"),
                "-frames:v","1","-threads","1","-q:v","2","-c:v","mjpeg","-f","image2pipe","pipe:1"]));
            let raw =
                crate::media::runner::capture(&self.ffmpeg, args, 8 * 1024 * 1024, None).await?;
            let log = String::from_utf8_lossy(&raw.stderr);
            let mut stamps = log
                .lines()
                .filter(|s| s.starts_with("[Parsed_showinfo_"))
                .filter_map(|s| s.split_once(" pts:"))
                .filter_map(|(_, s)| {
                    s.split_whitespace()
                        .next()
                        .and_then(|v| v.parse::<u64>().ok())
                });
            if stamps.next() != Some(start)
                || stamps.next().is_some()
                || jpeg_len(&raw.stdout) != Some(raw.stdout.len())
            {
                return Err(MediaError::InvalidOutput);
            }
            let hash = sha256(raw.stdout.as_slice()).map_err(staging)?;
            let target = directory.join(format!("{start}.jpg"));
            let mut file = tempfile::NamedTempFile::new_in(directory).map_err(staging)?;
            file.write_all(&raw.stdout).map_err(staging)?;
            if let Err(e) = file.persist_noclobber(&target) {
                if e.error.kind() != std::io::ErrorKind::AlreadyExists {
                    return Err(staging(e.error));
                }
                let existing = crate::local_file::open_authorized(directory, &target)?;
                if sha256(existing.take(raw.stdout.len() as u64 + 1)).map_err(staging)? != hash {
                    return Err(MediaError::InvalidOutput);
                }
            }
            hashes.push(hash);
        }
        Ok(hashes)
    }
    pub(super) async fn packet_clock(
        &self,
        media: &StagedMedia,
        stream: u32,
    ) -> Result<BTreeMap<u64, u64>, MediaError> {
        let mut args = strings([
            "-v",
            "error",
            "-select_streams",
            &stream.to_string(),
            "-show_entries",
            "packet=pts_time,duration_time",
            "-of",
            "csv=p=0",
        ]);
        args.extend(crate::media::input_options());
        args.push(media.path().into());
        let raw = capture_input(
            &self.ffprobe,
            args,
            16 * 1024 * 1024,
            None,
            Duration::from_secs(120),
            &[],
        )
        .await?;
        let mut clock = BTreeMap::new();
        for line in std::str::from_utf8(&raw.stdout)
            .map_err(|_| MediaError::InvalidOutput)?
            .lines()
        {
            let mut cells = line.split(',');
            let number = |v: Option<&str>| {
                v.and_then(|s| s.parse::<f64>().ok())
                    .filter(|x| x.is_finite())
            };
            if let (Some(t), Some(d)) = (number(cells.next()), number(cells.next()))
                && t >= 0.
                && d > 0.
                && t + d <= 86_401.
            {
                let ms = |s: f64| (s * 1000.).round_ties_even() as u64;
                let start = ms(t);
                let end = ms(t + d);
                if end <= start || clock.insert(start, end).is_some() {
                    return Err(MediaError::InvalidOutput);
                }
            }
        }
        if clock.is_empty() {
            return Err(MediaError::InvalidOutput);
        }
        Ok(clock)
    }

    pub(super) async fn reader_boards(
        &self,
        media: &StagedMedia,
        info: &MediaInfo,
        stream: u32,
        dir: &Path,
        step: u64,
        packets: &BTreeMap<u64, u64>,
    ) -> Result<Vec<BoardSlot>, MediaError> {
        let duration = info
            .duration_ms
            .filter(|d| (1..=3_600_000).contains(d))
            .ok_or(MediaError::InvalidWindow)?;
        let stream = info.select(StreamKind::Video, Some(stream))?;
        let mut args = ffmpeg_input(media, "info", Decoder::Cpu);
        args.insert(0, "-nostats".into());
        let folder = match step {
            1500 => "meter",
            2000 => "scenes",
            2500 => "boards",
            _ => return Err(MediaError::InvalidWindow),
        };
        let filter = format!(
            "select=gte(t\\,{:.1}*selected_n),settb=1/1000000,showinfo=checksum=0",
            step as f64 / 1000.
        );
        args.extend(strings([
            "-map",
            &format!("0:{stream}"),
            "-an",
            "-vf",
            &filter,
            "-fps_mode",
            "passthrough",
            "-frames:v",
            &(duration / step + 1).to_string(),
            "-threads",
            "1",
            "-q:v",
            "2",
            "-c:v",
            "mjpeg",
            "-f",
            "image2pipe",
            "pipe:1",
        ]));
        let output = crate::media::runner::capture_bounded(
            &self.ffmpeg,
            args,
            192 * 1024 * 1024,
            2 * 1024 * 1024,
            None,
            Duration::from_secs(480),
            &[],
        )
        .await?;
        let folder = dir.join(folder);
        fs::create_dir(&folder).map_err(staging)?;
        let mut remaining = output.stdout.as_slice();
        let mut slots = Vec::new();
        for line in String::from_utf8_lossy(&output.stderr)
            .lines()
            .filter(|s| s.starts_with("[Parsed_showinfo_") && s.contains(" pts:"))
        {
            let field = |name: &str| {
                line.split_once(name)
                    .and_then(|(_, field)| field.split_whitespace().next())
                    .and_then(|s| s.parse::<u64>().ok())
                    .ok_or(MediaError::InvalidOutput)
            };
            let time = field(" pts:")?;
            let index = slots.len();
            if time < step * 1000 * index as u64
                || time >= step * 1000 * (index as u64 + 1)
                || time >= duration * 1000
            {
                return Err(MediaError::InvalidOutput);
            }
            let ms = |us: u64| ((us as f64) / 1000.).round_ties_even() as u64;
            let pts_ms = ms(time);
            let end_ms = *packets.get(&pts_ms).ok_or(MediaError::InvalidOutput)?;
            if end_ms <= pts_ms || end_ms > duration + 1 {
                return Err(MediaError::InvalidOutput);
            }
            let bytes = jpeg_len(remaining)
                .filter(|n| *n <= 8 * 1024 * 1024)
                .ok_or(MediaError::InvalidOutput)?;
            let (image, rest) = remaining.split_at(bytes);
            fs::write(folder.join(format!("{index}.jpg")), image).map_err(staging)?;
            slots.push(BoardSlot {
                timestamp_us: time,
                pts_ms,
                end_ms,
                frame_sha256: sha256(image).map_err(staging)?,
            });
            remaining = rest;
        }
        if !remaining.is_empty() {
            return Err(MediaError::InvalidOutput);
        }
        Ok(slots)
    }
}

pub(super) fn check_measurements(
    rows: &[serde_json::Value],
    slots: &[BoardSlot],
    claims: &[serde_json::Value],
) -> Result<(), MediaError> {
    if rows.len() > 32 {
        return Err(MediaError::InvalidOutput);
    }
    for group in rows {
        let sources = group["source_context"]
            .as_array()
            .ok_or(MediaError::InvalidOutput)?;
        if sources.is_empty()
            || !sources.iter().all(|s| {
                claims
                    .iter()
                    .any(|c| ["text", "start_ms", "end_ms"].iter().all(|k| c[k] == s[k]))
            })
        {
            return Err(MediaError::InvalidOutput);
        }
        let frames = group["frames"]
            .as_array()
            .ok_or(MediaError::InvalidOutput)?;
        if frames.is_empty()
            || frames.len() > 32
            || !frames.iter().all(|f| {
                slots.iter().any(|s| {
                    f["pts_ms"].as_u64() == Some(s.pts_ms)
                        && f["end_ms"].as_u64() == Some(s.end_ms)
                        && f["frame_sha256"].as_str() == Some(&s.frame_sha256)
                        && f["bbox"].as_array().is_some_and(|b| {
                            b.len() == 4 && b.iter().all(|v| v.as_u64().is_some_and(|n| n < 8192))
                        })
                        && f["crop_sha256"].as_str().is_some_and(super::hash_text)
                })
            })
        {
            return Err(MediaError::InvalidOutput);
        }
    }
    Ok(())
}

pub(super) fn check(
    selected: &[VisualBoard],
    slots: &[BoardSlot],
    source: &str,
) -> Result<(), MediaError> {
    let mut times = HashSet::new();
    if selected.len() > 18
        || selected.iter().enumerate().any(|(i, b)| {
            b.source_rank != i + 1
                || b.video_sha256 != source
                || !times.insert(b.pts_ms)
                || !slots.iter().any(|s| {
                    b.pts_ms == s.pts_ms && b.end_ms == s.end_ms && b.frame_sha256 == s.frame_sha256
                })
        })
    {
        return Err(MediaError::InvalidOutput);
    }
    Ok(())
}
