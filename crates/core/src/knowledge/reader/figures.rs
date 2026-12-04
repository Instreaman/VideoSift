//! Presentation of authenticated original frames, measured regions and corroborated formulae.
use super::{IMAGE_BUDGET, ReaderError, escape, time_label};
use crate::media::observations::sha256;
use crate::media::visual::{VisualOutput, VisualRegion};
use base64::{Engine, engine::general_purpose::STANDARD};
use serde::Deserialize;
use serde_json::Value;
use std::collections::{BTreeMap, HashSet};
use std::io::Write;

#[derive(Deserialize)]
pub(super) struct Figure {
    pub evidence_id: String,
    pub pts_ms: u64,
    pub end_ms: u64,
    pub frame_sha256: String,
    bbox: Option<[u32; 4]>,
    crop_sha256: Option<String>,
    clip: Option<[u64; 2]>,
    notice: Option<String>,
}

fn measured(visual: &VisualOutput) -> impl Iterator<Item = &Value> {
    visual
        .measurements
        .iter()
        .flat_map(|group| group["frames"].as_array().into_iter().flatten())
}

pub(super) fn source_frame_hash(visual: &VisualOutput, start: u64, end: u64) -> Option<&str> {
    visual
        .boards
        .iter()
        .find(|f| (f.pts_ms, f.end_ms) == (start, end))
        .map(|f| f.frame_sha256.as_str())
        .or_else(|| {
            measured(visual)
                .find(|f| f["pts_ms"].as_u64() == Some(start) && f["end_ms"].as_u64() == Some(end))
                .and_then(|f| f["frame_sha256"].as_str())
        })
}

fn math_row(term: &str) -> Result<String, ReaderError> {
    let bytes = term.as_bytes();
    if bytes.is_empty() || bytes.len() > 512 {
        return Err(ReaderError::Evidence);
    }
    let mut at = 0;
    let mut row = String::from("<mrow>");
    let element = |s: &str| {
        let tag = if s.bytes().all(|b| b.is_ascii_digit()) {
            "mn"
        } else {
            "mi"
        };
        format!("<{tag}>{s}</{tag}>")
    };
    while at < bytes.len() {
        let start = at;
        if bytes[at].is_ascii_digit() {
            while at < bytes.len() && bytes[at].is_ascii_digit() {
                at += 1;
            }
        } else if bytes[at].is_ascii_alphabetic() {
            at += 1;
        } else {
            return Err(ReaderError::Evidence);
        }
        let base = element(&term[start..at]);
        if let Some(op @ (b'_' | b'^')) = bytes.get(at) {
            let tag = if *op == b'_' { "msub" } else { "msup" };
            if bytes.get(at + 1) != Some(&b'{') {
                return Err(ReaderError::Evidence);
            }
            at += 2;
            let start = at;
            while bytes.get(at).is_some_and(u8::is_ascii_alphanumeric) {
                at += 1;
            }
            if at == start || bytes.get(at) != Some(&b'}') {
                return Err(ReaderError::Evidence);
            }
            row.push_str(&format!(
                "<{tag}>{base}{}</{tag}>",
                element(&term[start..at])
            ));
            at += 1;
        } else {
            row.push_str(&base);
        }
    }
    row.push_str("</mrow>");
    Ok(row)
}

pub(super) type LabelAssets = BTreeMap<[u64; 2], BTreeMap<String, Vec<u8>>>;

pub(super) struct Renderer<'a> {
    visual: &'a VisualOutput,
    terminal: &'a BTreeMap<[u64; 2], Vec<u8>>,
    clips: &'a BTreeMap<[u64; 2], Value>,
    labels: Option<&'a LabelAssets>,
    video_sha256: &'a str,
    replay: bool,
    bytes: usize,
    anchors: HashSet<String>,
    semantic: usize,
}

impl<'a> Renderer<'a> {
    pub fn new(
        visual: &'a VisualOutput,
        terminal: &'a BTreeMap<[u64; 2], Vec<u8>>,
        clips: &'a BTreeMap<[u64; 2], Value>,
        video_sha256: &'a str,
        with_replay: bool,
    ) -> Result<Self, ReaderError> {
        if video_sha256.len() != 64
            || !video_sha256
                .bytes()
                .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        {
            return Err(ReaderError::Evidence);
        }
        Ok(Self {
            visual,
            terminal,
            clips,
            labels: None,
            video_sha256,
            replay: with_replay,
            bytes: 0,
            anchors: HashSet::new(),
            semantic: 0,
        })
    }

    pub fn bind_labels(&mut self, labels: &'a LabelAssets) {
        self.labels = Some(labels);
    }

    pub fn semantic_bytes(&self) -> usize {
        self.semantic
    }

    fn image(
        &mut self,
        out: &mut impl Write,
        hash: &str,
        bytes: &[u8],
        mime: &str,
        role: &str,
        label: &str,
    ) -> Result<(), ReaderError> {
        self.bytes = self
            .bytes
            .checked_add(bytes.len())
            .ok_or(ReaderError::Budget)?;
        if self.bytes > IMAGE_BUDGET {
            return Err(ReaderError::Budget);
        }
        if sha256(bytes)? != hash {
            return Err(ReaderError::Evidence);
        }
        write!(out, "<img")?;
        let id = format!("{role}-{hash}");
        if self.anchors.insert(id.clone()) {
            write!(out, " id=\"{id}\"")?;
        }
        write!(
            out,
            " alt=\"{label}\" data-sha256=\"{hash}\" src=\"data:image/{mime};base64,{}\">",
            STANDARD.encode(bytes)
        )?;
        Ok(())
    }

    fn replay(
        &self,
        out: &mut impl Write,
        start: u64,
        end: Option<u64>,
    ) -> Result<(), ReaderError> {
        let stamp = |t: u64| format!("{}.{:03}", t / 1000, t % 1000);
        let tail = end.map(|v| format!(",{}", stamp(v))).unwrap_or_default();
        if self.replay {
            write!(
                out,
                "<a href=\"video_{}.mp4#t={}{}\">",
                self.video_sha256,
                stamp(start),
                tail
            )?;
        }
        write!(out, "原片 {}", time_label(start))?;
        if let Some(end) = end {
            write!(out, "–{}", time_label(end))?;
        }
        if self.replay {
            write!(out, "</a>")?;
        }
        Ok(())
    }

    pub fn render(
        &mut self,
        out: &mut impl Write,
        figure: &Figure,
        owner: [u64; 2],
    ) -> Result<(), ReaderError> {
        let span = [figure.pts_ms, figure.end_ms];
        if !(owner[0] <= span[0] && span[0] < span[1] && span[1] <= owner[1])
            || self.visual.packet_spans.binary_search(&span).is_err()
        {
            return Err(ReaderError::Evidence);
        }
        let hash = &figure.frame_sha256;
        let authentic = source_frame_hash(self.visual, span[0], span[1]) == Some(hash);
        let bytes = if authentic {
            self.visual.assets.get(hash)
        } else if let Some(original) = self
            .labels
            .and_then(|m| m.get(&span))
            .and_then(|m| m.get(hash))
        {
            Some(original)
        } else {
            self.terminal.get(&span)
        }
        .ok_or(ReaderError::Evidence)?;
        let crop = match (&figure.bbox, &figure.crop_sha256) {
            (None, None) => None,
            (Some(bbox), Some(key)) => {
                if !measured(self.visual).any(|m| {
                    m["pts_ms"].as_u64() == Some(span[0])
                        && m["end_ms"].as_u64() == Some(span[1])
                        && m["frame_sha256"].as_str() == Some(hash)
                        && m["crop_sha256"].as_str() == Some(key)
                        && serde_json::from_value::<[u32; 4]>(m["bbox"].clone())
                            .ok()
                            .as_ref()
                            == Some(bbox)
                }) {
                    return Err(ReaderError::Evidence);
                }
                Some((
                    key,
                    self.visual.assets.get(key).ok_or(ReaderError::Evidence)?,
                ))
            }
            _ => return Err(ReaderError::Evidence),
        };
        write!(
            out,
            "<figure data-pts-ms=\"{}\" data-end-ms=\"{}\" data-frame=\"{}\">",
            span[0], span[1], hash
        )?;
        if let Some((key, data)) = crop {
            self.image(out, key, data, "png", "crop", "原片读数局部")?;
        }
        self.image(out, hash, bytes, "jpeg", "frame", "原片画面")?;
        write!(out, "<figcaption>")?;
        self.replay(out, span[0], Some(span[1]))?;
        if let Some(clip) = figure.clip {
            if !(owner[0] <= clip[0]
                && clip[0] <= span[0]
                && span[1] <= clip[1]
                && clip[1] <= owner[1])
                || !self.clips.get(&clip).is_some_and(|c| {
                    c["verified"].as_bool() == Some(true)
                        && c["start_ms"].as_u64() == Some(clip[0])
                        && c["end_ms"].as_u64() == Some(clip[1])
                })
            {
                return Err(ReaderError::Evidence);
            }
            write!(out, " · ")?;
            self.replay(out, clip[0], Some(clip[1]))?;
        }
        if let Some(notice) = &figure.notice {
            if notice.trim().is_empty() || notice.len() > super::SOURCE_BUDGET {
                return Err(ReaderError::Evidence);
            }
            self.semantic = self
                .semantic
                .checked_add(notice.len())
                .ok_or(ReaderError::Budget)?;
            write!(out, " · {}", escape(notice))?;
        }
        writeln!(out, "</figcaption></figure>")?;
        Ok(())
    }

    pub fn region(
        &mut self,
        out: &mut impl Write,
        r: &VisualRegion,
        owner: [u64; 2],
    ) -> Result<(), ReaderError> {
        let stamp = r.timestamp_us;
        let ms = (stamp as f64 / 1000.).round_ties_even() as u64;
        if !self.visual.regions.contains(r)
            || owner[0] >= owner[1]
            || !(owner[0]..=owner[1]).contains(&ms)
        {
            return Err(ReaderError::Evidence);
        }
        let full_hash = self
            .visual
            .region_frames
            .get(&stamp)
            .ok_or(ReaderError::Evidence)?;
        let full = self
            .visual
            .assets
            .get(full_hash)
            .ok_or(ReaderError::Evidence)?;
        let cropped = self
            .visual
            .assets
            .get(&r.crop_sha256)
            .ok_or(ReaderError::Evidence)?;
        write!(
            out,
            "<figure data-pts-ms=\"{ms}\" data-pts-us=\"{stamp}\" data-frame=\"{full_hash}\">"
        )?;
        self.image(out, &r.crop_sha256, cropped, "png", "crop", "原片板书局部")?;
        write!(out, "<details><summary>完整原片帧</summary>")?;
        self.image(out, full_hash, full, "png", "frame", "完整板书画面")?;
        write!(out, "</details><figcaption>")?;
        if self.replay {
            write!(
                out,
                "<a href=\"video_{}.mp4#t={}.{:06}\">",
                self.video_sha256,
                stamp / 1_000_000,
                stamp % 1_000_000
            )?;
        }
        write!(out, "原片 {}", time_label(ms))?;
        if self.replay {
            write!(out, "</a>")?;
        }
        write!(out, "</figcaption></figure>")?;
        for f in self
            .visual
            .factors
            .iter()
            .filter(|f| f.observations.contains(r))
        {
            let math = format!(
                "<math xmlns=\"http://www.w3.org/1998/Math/MathML\"><mfrac>{}{}</mfrac></math>",
                math_row(&f.numerator)?,
                math_row(&f.denominator)?
            );
            self.semantic = self
                .semantic
                .checked_add(math.len())
                .ok_or(ReaderError::Budget)?;
            writeln!(
                out,
                "<p>该段原片等式右侧含有因子 {math}（{}.{:03} 秒）。</p>",
                ms / 1000,
                ms % 1000
            )?;
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn figure_requires_exact_source_bytes_clock_owner_and_verified_clip() {
        let video = "0".repeat(64);
        let mut visual: VisualOutput = serde_json::from_value(json!({
            "regions":[],"factors":[],"boards":[],"scene_frames":[],"measurements":[],
            "packet_spans":[[20,30]]
        }))
        .unwrap();
        let data = b"source image from verified capture".to_vec();
        let hash = sha256(data.as_slice()).unwrap();
        let terminal = BTreeMap::from([([20, 30], data)]);
        let mut clips = BTreeMap::new();
        let mut figure: Figure = serde_json::from_value(json!({
            "evidence_id":"s1","pts_ms":20,"end_ms":30,"frame_sha256":hash,"clip":[15,35]
        }))
        .unwrap();
        {
            let mut renderer = Renderer::new(&visual, &terminal, &clips, &video, true).unwrap();
            assert!(renderer.render(&mut Vec::new(), &figure, [10, 40]).is_err());
        }
        clips.insert([15, 35], json!({"verified":true,"start_ms":15,"end_ms":35}));
        let mut renderer = Renderer::new(&visual, &terminal, &clips, &video, true).unwrap();
        let mut html = Vec::new();
        renderer.render(&mut html, &figure, [10, 40]).unwrap();
        assert!(String::from_utf8(html).unwrap().contains("#t=0.015,0.035"));
        assert!(renderer.render(&mut Vec::new(), &figure, [20, 30]).is_err());
        figure.frame_sha256 = "a".repeat(64);
        assert!(renderer.render(&mut Vec::new(), &figure, [10, 40]).is_err());
        visual.packet_spans.clear();
        figure.frame_sha256 = hash;
        assert!(
            Renderer::new(&visual, &terminal, &clips, &video, false)
                .unwrap()
                .render(&mut Vec::new(), &figure, [10, 40])
                .is_err()
        );
    }

    #[test]
    fn a_crop_from_another_source_frame_is_rejected() {
        let hash = sha256(&b"original"[..]).unwrap();
        let key = sha256(&b"crop"[..]).unwrap();
        let mut visual: VisualOutput = serde_json::from_value(json!({
            "regions":[],"factors":[],"boards":[],"scene_frames":[],"packet_spans":[[20,30]],
            "measurements":[{"frames":[{"pts_ms":20,"end_ms":30,"frame_sha256":hash,
                "crop_sha256":key,"bbox":[0,1,2,3]}]}]
        }))
        .unwrap();
        visual.assets.insert(hash.clone(), b"original".to_vec());
        visual.assets.insert(key.clone(), b"crop".to_vec());
        let mut figure: Figure = serde_json::from_value(json!({"evidence_id":"s","pts_ms":20,
              "end_ms":30,"frame_sha256":hash,"crop_sha256":key,"bbox":[0,1,2,3]}))
        .unwrap();
        let terminal = BTreeMap::new();
        let clips = BTreeMap::new();
        let video = "e".repeat(64);
        let mut renderer = Renderer::new(&visual, &terminal, &clips, &video, false).unwrap();
        renderer.render(&mut Vec::new(), &figure, [20, 30]).unwrap();
        figure.bbox = Some([2, 1, 2, 3]);
        assert!(renderer.render(&mut Vec::new(), &figure, [20, 30]).is_err());
    }

    #[test]
    fn formula_has_only_supported_mathml_atoms() {
        assert_eq!(
            math_row("m_{1}m_{2}").unwrap(),
            "<mrow><msub><mi>m</mi><mn>1</mn></msub><msub><mi>m</mi><mn>2</mn></msub></mrow>"
        );
        for invalid in ["x^2", "x_{}", "x_{1}</mi>", "\\sqrt{x}"] {
            assert!(math_row(invalid).is_err());
        }
    }

    #[test]
    fn published_factor_requires_registered_crop_and_its_own_clock() {
        let crop = sha256(&b"selected region"[..]).unwrap();
        let frame = sha256(&b"source frame"[..]).unwrap();
        let reg = json!({"citation_id":"original_item","timestamp_us":10_000_123,
                        "box":[0,0,10,5],"crop_sha256":crop,"crop_rgb_sha256":crop,
                        "model_input_sha256":crop});
        let mut visual: VisualOutput = serde_json::from_value(json!({"regions":[reg],
            "factors":[{"numerator":"a","denominator":"b^{2}","observations":[reg]}],
            "boards":[],"scene_frames":[],"measurements":[]}))
        .unwrap();
        visual.region_frames.insert(10_000_123, frame.clone());
        visual.assets.insert(frame, b"source frame".to_vec());
        visual.assets.insert(crop, b"selected region".to_vec());
        let terminal = BTreeMap::new();
        let clips = BTreeMap::new();
        let video = "a".repeat(64);
        let mut renderer = Renderer::new(&visual, &terminal, &clips, &video, true).unwrap();
        let mut html = Vec::new();
        assert!(
            renderer
                .region(&mut html, &visual.regions[0], [10001, 13000])
                .is_err()
        );
        renderer
            .region(&mut html, &visual.regions[0], [9000, 12000])
            .unwrap();
        let html = String::from_utf8(html).unwrap();
        let start = html.find("<math").unwrap();
        let end = html.find("</math>").unwrap() + 7;
        assert_eq!(renderer.semantic_bytes(), end - start);
        assert!(html.contains("#t=10.000123"));
        assert!(html.contains("<msup><mi>b</mi><mn>2</mn></msup>"));
    }
}
