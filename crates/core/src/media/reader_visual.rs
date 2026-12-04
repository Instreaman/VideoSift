//! Source-derived board nominations and independently corroborated formula factors.

#[path = "reader_boards.rs"]
mod boards;
#[path = "reader_formula.rs"]
mod formula;
#[path = "reader_labels.rs"]
mod labels;
use super::observations::{capture_input, sha256};
use super::{
    Decoder, MediaError, MediaInfo, MediaTools, StagedMedia, StreamKind, ffmpeg_input, staging,
    strings,
};
use crate::local_file::open_authorized;
pub use boards::{SceneFrame, VisualBoard};
pub use labels::LabelConfig;
use serde::{Deserialize, Serialize};
use serde_json::json;
use std::collections::{BTreeMap, HashMap, HashSet};
use std::fs;
use std::io::Read;
use std::path::Path;
use std::time::Duration;

pub struct VisualConfig<'a> {
    pub claims: &'a [serde_json::Value],
    pub stream: u32,
    pub python: &'a Path,
    pub worker: &'a Path,
    pub cache: Option<(&'a Path, &'a str)>,
    pub models: &'a Path,
    pub paddle_python: Option<&'a Path>,
    pub scratch: &'a Path,
}

#[derive(Serialize)]
pub struct VisualCitation {
    pub evidence_id: String,
    pub start_ms: u64,
    pub end_ms: u64,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct VisualOutput {
    pub regions: Vec<VisualRegion>,
    pub factors: Vec<VisualFactor>,
    pub boards: Vec<VisualBoard>,
    pub scene_frames: Vec<SceneFrame>,
    pub measurements: Vec<serde_json::Value>,
    #[serde(default)]
    pub packet_spans: Vec<[u64; 2]>,
    /// Only original bytes independently matched to a private source-frame slot.
    #[serde(skip)]
    pub(crate) assets: BTreeMap<String, Vec<u8>>,
    #[serde(skip)]
    pub(crate) region_frames: BTreeMap<u64, String>,
}

impl VisualOutput {
    fn retain_asset(&mut self, root: &Path, slot: &Path, digest: &str) -> Result<(), MediaError> {
        if self.assets.contains_key(digest) {
            return Ok(());
        }
        let data = read_cache(root, slot, 8 * 1024 * 1024)?;
        if sha256(data.as_slice()).map_err(staging)? != digest
            || self.assets.values().map(Vec::len).sum::<usize>() + data.len() > 96 * 1024 * 1024
        {
            return Err(MediaError::InvalidOutput);
        }
        self.assets.insert(digest.to_owned(), data);
        Ok(())
    }
}

#[derive(Deserialize, Serialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct VisualRegion {
    pub citation_id: String,
    pub timestamp_us: u64,
    #[serde(rename = "box")]
    pub box_xyxy: [u32; 4],
    pub crop_sha256: String,
    pub crop_rgb_sha256: String,
    pub model_input_sha256: Option<String>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct VisualFactor {
    pub numerator: String,
    pub denominator: String,
    pub observations: Vec<VisualRegion>,
}

fn hash_text(s: &str) -> bool {
    s.len() == 64
        && s.bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

fn read_cache(root: &Path, relative: &Path, limit: usize) -> Result<Vec<u8>, MediaError> {
    let mut bytes = Vec::new();
    open_authorized(root, relative)?
        .take(limit as u64 + 1)
        .read_to_end(&mut bytes)
        .map_err(staging)?;
    if bytes.len() > limit {
        return Err(MediaError::InputLimit);
    }
    Ok(bytes)
}

fn stage_cache(
    root: &Path,
    digest: &str,
    target: &Path,
) -> Result<BTreeMap<String, Option<String>>, MediaError> {
    let bytes = read_cache(root, Path::new("index.json"), 4096)?;
    if sha256(bytes.as_slice()).map_err(staging)? != digest {
        return Err(MediaError::InvalidOutput);
    }
    let pins: BTreeMap<String, Option<String>> =
        serde_json::from_slice(&bytes).map_err(|_| MediaError::InvalidOutput)?;
    if pins.len() != 2 || !pins.contains_key("pix") || !pins.contains_key("paddle") {
        return Err(MediaError::InvalidOutput);
    }
    for (name, hash) in &pins {
        if let Some(hash) = hash {
            if !hash_text(hash) {
                return Err(MediaError::InvalidOutput);
            }
            fs::create_dir(target.join(name)).map_err(staging)?;
            for file in ["predictions.details.jsonl", "predictions.receipt.json"] {
                let path = Path::new(name).join(file);
                let data = read_cache(root, &path, 8 * 1024 * 1024)?;
                fs::write(target.join(path), data).map_err(staging)?;
            }
        }
    }
    let manifest = read_cache(root, Path::new("input-manifest.json"), 8 * 1024 * 1024)?;
    let parsed: serde_json::Value =
        serde_json::from_slice(&manifest).map_err(|_| MediaError::InvalidOutput)?;
    let cases = parsed["cases"]
        .as_array()
        .filter(|a| a.len() <= 4096)
        .ok_or(MediaError::InvalidOutput)?;
    let inputs = target.join("model-inputs");
    fs::create_dir(&inputs).map_err(staging)?;
    let mut distinct = HashSet::new();
    let mut total = 0;
    for case in cases {
        let hash = case["sha256"]
            .as_str()
            .filter(|s| hash_text(s))
            .ok_or(MediaError::InvalidOutput)?;
        if !distinct.insert(hash) {
            continue;
        }
        let slot = format!("{hash}.png");
        let data = read_cache(
            root,
            &Path::new("model-inputs").join(&slot),
            2 * 1024 * 1024,
        )?;
        total += data.len();
        if total > 64 * 1024 * 1024 || sha256(data.as_slice()).map_err(staging)? != hash {
            return Err(MediaError::InvalidOutput);
        }
        fs::write(inputs.join(slot), data).map_err(staging)?;
    }
    fs::write(target.join("input-manifest.json"), manifest).map_err(staging)?;
    Ok(pins)
}

struct GridFrame {
    stamp: u64,
    width: u32,
    height: u32,
    digest: String,
}

fn take_png(data: &[u8]) -> Option<(&[u8], u32, u32)> {
    if data.get(..16)? != b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR" {
        return None;
    }
    let number = |offset| {
        Some(u32::from_be_bytes(
            data.get(offset..offset + 4)?.try_into().ok()?,
        ))
    };
    let (w, h) = (number(16)?, number(20)?);
    if !(1..=1920).contains(&w) || !(1..=1080).contains(&h) {
        return None;
    }
    let mut at = 8;
    loop {
        let size = usize::try_from(number(at)?).ok()?;
        let tag = data.get(at + 4..at + 8)?;
        at = at.checked_add(12)?.checked_add(size)?;
        if at > data.len() || at > 8 * 1024 * 1024 {
            return None;
        }
        if tag == b"IEND" {
            return (size == 0).then_some((&data[..at], w, h));
        }
    }
}

impl MediaTools {
    async fn visual_grid(
        &self,
        media: &StagedMedia,
        info: &MediaInfo,
        stream: u32,
        dir: &Path,
    ) -> Result<Vec<GridFrame>, MediaError> {
        if info.source_id != media.source_id() {
            return Err(MediaError::InvalidStream);
        }
        let duration = info
            .duration_ms
            .filter(|d| (1..=3_600_000).contains(d))
            .ok_or(MediaError::InvalidWindow)?;
        let index = info.select(StreamKind::Video, Some(stream))?;
        let mut args = ffmpeg_input(media, "info", Decoder::Cpu);
        args.insert(0, "-nostats".into());
        args.extend(strings([
            "-map",
            &format!("0:{index}"),
            "-an",
            "-vf",
            "select=gte(t\\,5+10*selected_n),settb=1/1000000,format=rgb24,showinfo=checksum=0",
            "-fps_mode",
            "passthrough",
            "-frames:v",
            &(duration / 10_000 + 1).to_string(),
            "-threads",
            "1",
            "-c:v",
            "png",
            "-f",
            "image2pipe",
            "pipe:1",
        ]));
        let raw = capture_input(
            &self.ffmpeg,
            args,
            192 * 1024 * 1024,
            None,
            Duration::from_secs(300),
            &[],
        )
        .await?;
        fs::create_dir(dir.join("frames")).map_err(staging)?;
        let mut remaining = raw.stdout.as_slice();
        let mut frames = Vec::new();
        for field in String::from_utf8_lossy(&raw.stderr)
            .lines()
            .filter(|l| l.starts_with("[Parsed_showinfo_"))
            .filter_map(|l| l.split_once(" pts:").map(|(_, s)| s))
        {
            let ordinal = frames.len();
            let stamp: u64 = field
                .split_whitespace()
                .next()
                .and_then(|t| t.parse().ok())
                .ok_or(MediaError::InvalidOutput)?;
            let start = 5_000_000 + 10_000_000 * ordinal as u64;
            if !(start..start + 10_000_000).contains(&stamp) || stamp >= duration * 1000 {
                return Err(MediaError::InvalidOutput);
            }
            let (png, width, height) = take_png(remaining).ok_or(MediaError::InvalidOutput)?;
            fs::write(dir.join("frames").join(format!("{ordinal}.png")), png).map_err(staging)?;
            frames.push(GridFrame {
                stamp,
                width,
                height,
                digest: sha256(png).map_err(staging)?,
            });
            remaining = &remaining[png.len()..];
        }
        if !remaining.is_empty() {
            return Err(MediaError::InvalidOutput);
        }
        Ok(frames)
    }

    pub async fn reader_visual(
        &self,
        media: &StagedMedia,
        info: &MediaInfo,
        cfg: &VisualConfig<'_>,
        citations: &[VisualCitation],
    ) -> Result<VisualOutput, MediaError> {
        if citations.len() > 32
            || !cfg.python.is_absolute()
            || !cfg.worker.is_absolute()
            || !cfg.scratch.is_absolute()
        {
            return Err(MediaError::InvalidOutput);
        }
        let temp = tempfile::tempdir_in(cfg.scratch).map_err(staging)?;
        let dir = temp.path();
        let pins = match cfg.cache {
            Some((root, digest)) => stage_cache(root, digest, dir)?,
            None => BTreeMap::new(),
        };
        let grid = self.visual_grid(media, info, cfg.stream, dir).await?;
        let slots: Vec<_> = grid
            .iter()
            .map(|f| json!({"timestamp_us":f.stamp,"sha256":f.digest}))
            .collect();
        let packets = self.packet_clock(media, cfg.stream).await?;
        let boards = self
            .reader_boards(media, info, cfg.stream, dir, 2500, &packets)
            .await?;
        let scenes = self
            .reader_boards(media, info, cfg.stream, dir, 2000, &packets)
            .await?;
        // A segmented reading requires an instrument anchor. This cheap prefilter admits
        // all strings the worker can accept; the frozen speech rule runs on complete claims.
        let meters = cfg.claims.iter().any(|c| {
            c["text"].as_str().is_some_and(|text| {
                let lower = text.to_ascii_lowercase();
                [
                    "gauge",
                    "sensor",
                    "meter",
                    "dial",
                    "readout",
                    "digital",
                    "analog",
                    "instrument",
                    "numerical",
                    "read",
                ]
                .iter()
                .any(|s| lower.contains(s))
            })
        });
        let meter = if meters {
            self.reader_boards(media, info, cfg.stream, dir, 1500, &packets)
                .await?
        } else {
            Vec::new()
        };
        let source_hash =
            sha256(fs::File::open(media.path()).map_err(staging)?).map_err(staging)?;
        let job = json!({"frames":slots,"citations":citations,"cache_receipts":pins,"cold_formula":cfg.cache.is_none(),"boards":boards,"scenes":scenes,"meter":meter,"claims":cfg.claims,"video_sha256":source_hash});
        fs::write(
            dir.join("frames.json"),
            serde_json::to_vec(&job).map_err(|_| MediaError::InvalidOutput)?,
        )
        .map_err(staging)?;
        let args = vec![
            "-I".into(),
            cfg.worker.as_os_str().into(),
            dir.as_os_str().into(),
        ];
        let raw = capture_input(
            cfg.python,
            args,
            1024 * 1024,
            None,
            Duration::from_secs(300),
            &[],
        )
        .await?;
        let mut result: VisualOutput =
            serde_json::from_slice(&raw.stdout).map_err(|_| MediaError::InvalidOutput)?;
        boards::check(&result.boards, &boards, &source_hash)?;
        boards::check_scenes(&result.scene_frames, &scenes, &source_hash)?;
        boards::check_measurements(&result.measurements, &meter, cfg.claims)?;
        result.packet_spans = packets
            .into_iter()
            .map(|(start, end)| [start, end])
            .collect();
        if result.regions.len() > 4 || result.factors.len() > 32 {
            return Err(MediaError::InvalidOutput);
        }
        let lookup: HashMap<_, _> = grid
            .iter()
            .enumerate()
            .map(|(i, g)| (g.stamp, (i, g)))
            .collect();
        let mut seen = HashSet::new();
        for r in &result.regions {
            let &(slot, f) = lookup
                .get(&r.timestamp_us)
                .ok_or(MediaError::InvalidOutput)?;
            let [x, y, right, bottom] = r.box_xyxy;
            let cited = citations.iter().any(|c| {
                c.evidence_id == r.citation_id
                    && c.start_ms <= f.stamp / 1000
                    && f.stamp / 1000 < c.end_ms
            });
            if !cited
                || !seen.insert((f.stamp, r.box_xyxy))
                || !(x < right && right <= f.width && y < bottom && bottom <= f.height)
                || !hash_text(&r.crop_sha256)
                || !hash_text(&r.crop_rgb_sha256)
                || r.model_input_sha256.as_ref().is_some_and(|s| !hash_text(s))
            {
                return Err(MediaError::InvalidOutput);
            }
            let mut args = strings([
                "-hide_banner",
                "-nostdin",
                "-v",
                "error",
                "-protocol_whitelist",
                "file",
                "-format_whitelist",
                "png_pipe",
                "-i",
            ]);
            args.push(dir.join("frames").join(format!("{slot}.png")).into());
            args.extend(strings([
                "-vf",
                &format!("crop={}:{}:{x}:{y}", right - x, bottom - y),
                "-frames:v",
                "1",
                "-threads",
                "1",
                "-pix_fmt",
                "rgb24",
                "-f",
                "rawvideo",
                "pipe:1",
            ]));
            let limit = ((right - x) * (bottom - y) * 3) as usize;
            let pixels = super::runner::capture(&self.ffmpeg, args, limit, None).await?;
            if pixels.stdout.len() != limit
                || sha256(pixels.stdout.as_slice()).map_err(staging)? != r.crop_rgb_sha256
            {
                return Err(MediaError::InvalidOutput);
            }
            // Independently decode the worker's presentation PNG and require the exact
            // RGB values we just cropped from the original frame with FFmpeg.
            let crop_path = Path::new("crops").join(format!("{}.png", r.crop_sha256));
            let crop = read_cache(dir, &crop_path, 8 * 1024 * 1024)?;
            if take_png(&crop).map(|(p, w, h)| (p.len(), w, h))
                != Some((crop.len(), right - x, bottom - y))
                || sha256(crop.as_slice()).map_err(staging)? != r.crop_sha256
            {
                return Err(MediaError::InvalidOutput);
            }
            let mut args = strings([
                "-hide_banner",
                "-nostdin",
                "-v",
                "error",
                "-protocol_whitelist",
                "file",
                "-format_whitelist",
                "png_pipe",
                "-i",
            ]);
            args.push(dir.join(crop_path).into());
            args.extend(strings([
                "-frames:v",
                "1",
                "-threads",
                "1",
                "-pix_fmt",
                "rgb24",
                "-f",
                "rawvideo",
                "pipe:1",
            ]));
            let displayed = super::runner::capture(&self.ffmpeg, args, limit, None).await?;
            if displayed.stdout != pixels.stdout {
                return Err(MediaError::InvalidOutput);
            }
        }
        if cfg.cache.is_none() {
            result.factors = formula::cold_factors(dir, cfg, &result.regions).await?;
            if result.factors.len() > 32 {
                return Err(MediaError::InvalidOutput);
            }
        }
        for factor in &result.factors {
            let valid = |s: &str| {
                !s.is_empty()
                    && s.len() <= 512
                    && s.bytes()
                        .all(|b| b.is_ascii_alphanumeric() || b"_^{}".contains(&b))
            };
            let claims = &factor.observations;
            if !valid(&factor.numerator)
                || !valid(&factor.denominator)
                || claims.len() > 4
                || !claims
                    .iter()
                    .all(|r| r.model_input_sha256.is_some() && result.regions.contains(r))
                || !claims.iter().any(|a| {
                    claims.iter().any(|b| {
                        a.timestamp_us.abs_diff(b.timestamp_us) >= 30_000_000
                            && a.crop_rgb_sha256 != b.crop_rgb_sha256
                    })
                })
            {
                return Err(MediaError::InvalidOutput);
            }
        }
        let mut assets = Vec::new();
        for r in &result.regions {
            let (slot, grid) = lookup[&r.timestamp_us];
            result
                .region_frames
                .insert(r.timestamp_us, grid.digest.clone());
            assets.push((format!("frames/{slot}.png"), grid.digest.clone()));
            assets.push((
                format!("crops/{}.png", r.crop_sha256),
                r.crop_sha256.clone(),
            ));
        }
        for b in &result.boards {
            let slot = boards
                .iter()
                .position(|s| s.pts_ms == b.pts_ms)
                .ok_or(MediaError::InvalidOutput)?;
            assets.push((format!("boards/{slot}.jpg"), b.frame_sha256.clone()));
        }
        for group in &result.measurements {
            for f in group["frames"]
                .as_array()
                .ok_or(MediaError::InvalidOutput)?
            {
                let slot = meter
                    .iter()
                    .position(|s| Some(s.pts_ms) == f["pts_ms"].as_u64())
                    .ok_or(MediaError::InvalidOutput)?;
                let crop = f["crop_sha256"].as_str().ok_or(MediaError::InvalidOutput)?;
                assets.push((
                    format!("meter/{slot}.jpg"),
                    meter[slot].frame_sha256.clone(),
                ));
                assets.push((format!("crops/{crop}.png"), crop.to_owned()));
            }
        }
        for (slot, digest) in assets {
            result.retain_asset(dir, Path::new(&slot), &digest)?;
        }
        Ok(result)
    }
}
