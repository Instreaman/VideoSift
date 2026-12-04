//! Check each source passage before publishing the separate illustrated reader.
use super::composition::Attachments;
use super::{ReaderError, SOURCE_BUDGET, escape, figures, time_label};
use crate::media::visual::VisualOutput;
use crate::media::{MediaInfo, MediaTools, StagedMedia};
use serde::Deserialize;
use serde_json::Value;
use std::collections::{HashMap, HashSet};
use std::io::Write;

#[derive(Deserialize)]
pub(super) struct Revision {
    version: u32,
    video_sha256: String,
    captions_sha256: String,
    aliases: HashMap<String, String>,
    base_records: Vec<Value>,
    display_bytes: usize,
    sources: Vec<Source>,
    cards: Vec<Card>,
}
impl Revision {
    pub(super) fn verify_sources(
        &self,
        speech: &Value,
        visual: &VisualOutput,
        attachments: &Attachments,
    ) -> Result<(), ReaderError> {
        for row in &self.sources {
            row.verify(speech, visual, attachments).map_err(|err| {
                err.at("Citation text, clock or original frame could not be verified")
            })?;
        }
        Ok(())
    }
}
#[derive(Deserialize)]
struct Source {
    evidence_id: String,
    kind: String,
    start_ms: u64,
    end_ms: u64,
    quote: String,
    parts: Vec<Part>,
}
#[derive(Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
enum Part {
    Unit { index: usize },
    Words { first: usize, last: usize },
    SubtitleExcerpt(super::excerpt::Excerpt),
    CompactIndexCaption(super::excerpt::Excerpt),
    RetimedUnit(super::excerpt::RetimedUnit),
}

#[derive(Deserialize)]
struct Card {
    knowledge_item_id: String,
    body: String,
    question: String,
    #[serde(default)]
    count_review_question: bool,
    published_question: Option<String>,
    evidence_ids: Vec<String>,
    support: Vec<Support>,
    figures: Vec<figures::Figure>,
}
#[derive(Deserialize)]
struct Support {
    evidence_id: String,
    start_ms: u64,
    end_ms: u64,
    text: String,
}

impl Support {
    fn verified(&self, row: &Source, speech: &Value) -> bool {
        if self.text.trim().is_empty() || !row.covers(self.start_ms, self.end_ms) {
            return false;
        }
        if row.quote.contains(&self.text)
            && speech["units"].as_array().is_some_and(|units| {
                units.iter().any(|u| {
                    u["start_ms"] == self.start_ms
                        && u["end_ms"] == self.end_ms
                        && u["text"].as_str().is_some_and(|t| t.contains(&self.text))
                })
            })
        {
            return true;
        }
        if row.start_ms == self.start_ms
            && row.end_ms == self.end_ms
            && row.quote.contains(&self.text)
        {
            return true;
        }
        for part in &row.parts {
            let excerpt = match part {
                Part::SubtitleExcerpt(s) => s.resolve(speech),
                Part::CompactIndexCaption(s) => s.resolve_compact(speech),
                Part::RetimedUnit(u) => u.resolve(speech),
                _ => continue,
            };
            if excerpt.is_ok_and(|(t, a, b)| {
                a == self.start_ms && b == self.end_ms && t.contains(&self.text)
            }) {
                return true;
            }
        }
        // Configuration relations quote consecutive words from the original timed recognition.
        let Some(words) = speech["observations"]["observations"]["words"].as_array() else {
            return false;
        };
        let read: Vec<_> = words
            .iter()
            .filter(|w| {
                w[1].as_u64().is_some_and(|a| a >= self.start_ms)
                    && w[2].as_u64().is_some_and(|b| b <= self.end_ms)
            })
            .collect();
        let text = read
            .iter()
            .filter_map(|w| w[0].as_str())
            .collect::<Vec<_>>()
            .join(" ");
        let normalize = |s: &str| {
            s.split(|c: char| !c.is_alphanumeric() && c != '-' && c != char::from(39))
                .filter(|t| !t.is_empty())
                .map(str::to_lowercase)
                .collect::<Vec<_>>()
        };
        read.first().is_some_and(|w| w[1] == self.start_ms)
            && read.last().is_some_and(|w| w[2] == self.end_ms)
            && normalize(&text) == normalize(&self.text)
    }
}

fn valid_id(id: &str) -> bool {
    !id.is_empty()
        && id.len() <= 128
        && id
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'-'))
}

impl Source {
    fn covers(&self, start: u64, end: u64) -> bool {
        self.start_ms <= start && start < end && end <= self.end_ms
    }
    fn verify(
        &self,
        speech: &Value,
        visual: &VisualOutput,
        attachments: &Attachments,
    ) -> Result<(), ReaderError> {
        let bad = ReaderError::Evidence;
        if !valid_id(&self.evidence_id) || self.start_ms >= self.end_ms || self.quote.is_empty() {
            return Err(bad);
        }
        if self.kind == "video_frame" {
            let prefix = format!(
                "Original video frame at {:.3} s; SHA-256 ",
                self.start_ms as f64 / 1000.
            );
            let hash = self
                .quote
                .strip_prefix(&prefix)
                .and_then(|s| s.strip_suffix('.'))
                .ok_or(bad)?;
            if self.parts.is_empty()
                && (figures::source_frame_hash(visual, self.start_ms, self.end_ms) == Some(hash)
                    || attachments
                        .labels
                        .get(&[self.start_ms, self.end_ms])
                        .is_some_and(|assets| assets.contains_key(hash)))
            {
                return Ok(());
            }
            return Err(ReaderError::Evidence);
        }
        if self.kind != "speech" || self.parts.is_empty() {
            return Err(bad);
        }
        let units = speech["units"].as_array().ok_or(ReaderError::Evidence)?;
        let words = speech["observations"]["observations"]["words"]
            .as_array()
            .ok_or(ReaderError::Evidence)?;
        let mut remaining = self.quote.as_str();
        let mut first = None;
        let mut last = 0;
        let mut append = |text: &str, start: u64, end: u64| -> Result<(), ReaderError> {
            if !self.covers(start, end) || first.is_some() && end < last {
                return Err(ReaderError::Evidence);
            }
            if first.is_some() {
                remaining = remaining.strip_prefix(' ').ok_or(ReaderError::Evidence)?;
            }
            remaining = remaining.strip_prefix(text).ok_or(ReaderError::Evidence)?;
            first.get_or_insert(start);
            last = end;
            Ok(())
        };
        for part in &self.parts {
            match *part {
                Part::SubtitleExcerpt(ref excerpt) => {
                    let (text, start, end) = excerpt.resolve(speech)?;
                    append(&text, start, end)?;
                }
                Part::CompactIndexCaption(ref excerpt) => {
                    let (text, start, end) = excerpt.resolve_compact(speech)?;
                    append(&text, start, end)?;
                }
                Part::RetimedUnit(ref unit) => {
                    let (text, start, end) = unit.resolve(speech)?;
                    append(&text, start, end)?;
                }
                Part::Unit { index } => {
                    let u = units.get(index).ok_or(ReaderError::Evidence)?;
                    append(
                        u["text"].as_str().ok_or(ReaderError::Evidence)?,
                        u["start_ms"].as_u64().ok_or(ReaderError::Evidence)?,
                        u["end_ms"].as_u64().ok_or(ReaderError::Evidence)?,
                    )?;
                }
                Part::Words { first, last } => {
                    if first > last {
                        return Err(ReaderError::Evidence);
                    }
                    for w in words.get(first..=last).ok_or(ReaderError::Evidence)? {
                        append(
                            w[0].as_str().ok_or(ReaderError::Evidence)?,
                            w[1].as_u64().ok_or(ReaderError::Evidence)?,
                            w[2].as_u64().ok_or(ReaderError::Evidence)?,
                        )?;
                    }
                }
            }
        }
        if !remaining.is_empty() || first != Some(self.start_ms) || last != self.end_ms {
            return Err(bad);
        }
        Ok(())
    }
}

pub(super) struct Publisher<'a> {
    pub media: &'a StagedMedia,
    pub info: &'a MediaInfo,
    pub stream: u32,
    pub tools: &'a MediaTools,
    pub with_replay: bool,
}
impl Publisher<'_> {
    pub async fn write(
        &self,
        file: &mut impl Write,
        task: i64,
        speech: &Value,
        visual: &VisualOutput,
        rev: &Revision,
        terminal: &Attachments,
    ) -> Result<(), ReaderError> {
        if rev.version != 1
            || speech["video_sha256"] != rev.video_sha256
            || speech["captions_sha256"] != rev.captions_sha256
            || rev.sources.is_empty()
            || rev.sources.len() > 32
            || rev.cards.is_empty()
            || rev.cards.len() > 1000
        {
            return Err(ReaderError::Evidence);
        }
        let mut sources = HashMap::new();
        for row in &rev.sources {
            if sources.insert(row.evidence_id.as_str(), row).is_some() {
                return Err(ReaderError::Evidence);
            }
        }
        writeln!(
            file,
            "<!doctype html><html lang=\"en\"><meta charset=\"utf-8\"><meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; img-src data:\"><title>VideoSift 图文笔记</title><main data-version=\"1\" data-task=\"{task}\" data-stream=\"{}\" data-video=\"{}\" data-captions=\"{}\"><h1>图文笔记</h1>",
            self.stream, rev.video_sha256, rev.captions_sha256
        )?;
        let mut ids = HashSet::new();
        let mut display = 0;
        let mut renderer = figures::Renderer::new(
            visual,
            &terminal.frames,
            &terminal.clips,
            &rev.video_sha256,
            self.with_replay,
        )?;
        renderer.bind_labels(&terminal.labels);
        for c in &rev.cards {
            display += c.body.len() + usize::from(!ids.is_empty());
            if c.count_review_question != c.published_question.is_some() {
                return Err(ReaderError::Evidence);
            }
            if let Some(replacement) = &c.published_question {
                if replacement.is_empty() || !c.question.contains(replacement) {
                    return Err(ReaderError::Evidence);
                }
                display += replacement.len();
            }
            if display > SOURCE_BUDGET {
                return Err(ReaderError::Budget);
            }
            if !valid_id(&c.knowledge_item_id)
                || !ids.insert(&c.knowledge_item_id)
                || c.body.trim().is_empty()
                || c.evidence_ids.is_empty()
                || c.evidence_ids
                    .iter()
                    .any(|id| !sources.contains_key(id.as_str()))
            {
                return Err(ReaderError::Evidence);
            }
            writeln!(
                file,
                "<article id=\"{}\"><h2>{}</h2><p>{}</p>",
                c.knowledge_item_id,
                escape(&c.question),
                escape(&c.body).replace('\n', "<br>")
            )?;
            for id in &c.evidence_ids {
                let s = sources[id.as_str()];
                write!(
                    file,
                    " <a href=\"#cite_{}\">原片引文 {}–{}</a>",
                    id,
                    time_label(s.start_ms),
                    time_label(s.end_ms)
                )?;
                if self.with_replay {
                    write!(
                        file,
                        " <a href=\"video_{}.mp4#t={:.3},{:.3}\">播放引文</a>",
                        rev.video_sha256,
                        s.start_ms as f64 / 1000.,
                        s.end_ms as f64 / 1000.
                    )?;
                }
            }
            for s in &c.support {
                if !c.evidence_ids.contains(&s.evidence_id)
                    || !s.verified(sources[s.evidence_id.as_str()], speech)
                {
                    return Err(ReaderError::Stage(
                        "A displayed passage does not match its timed source",
                    ));
                }
                write!(
                    file,
                    " <a href=\"#cite_{}\">{}–{}</a>",
                    s.evidence_id,
                    time_label(s.start_ms),
                    time_label(s.end_ms)
                )?;
                if self.with_replay {
                    write!(
                        file,
                        " <a href=\"video_{}.mp4#t={:.3},{:.3}\" data-start-ms=\"{}\" data-end-ms=\"{}\">播放此段</a>",
                        rev.video_sha256,
                        s.start_ms as f64 / 1000.,
                        s.end_ms as f64 / 1000.,
                        s.start_ms,
                        s.end_ms
                    )?;
                }
            }
            for f in &c.figures {
                let owner = sources
                    .get(f.evidence_id.as_str())
                    .ok_or(ReaderError::Evidence)?;
                if !c.evidence_ids.contains(&f.evidence_id) || !owner.covers(f.pts_ms, f.end_ms) {
                    return Err(ReaderError::Evidence);
                }
                renderer
                    .render(file, f, [owner.start_ms, owner.end_ms])
                    .map_err(|err| {
                        err.at("A figure could not be bound to its source frame and time interval")
                    })?;
            }
            if let Some(index) = c
                .knowledge_item_id
                .strip_prefix("item_")
                .and_then(|v| v.parse::<usize>().ok())
                .and_then(|v| v.checked_sub(1))
            {
                let base = &rev.base_records.get(index).ok_or(ReaderError::Evidence)?["segment"];
                let id = base["evidence_id"].as_str().ok_or(ReaderError::Evidence)?;
                let owner = rev.aliases.get(id).ok_or(ReaderError::Evidence)?;
                let a = base["start_ms"].as_u64().ok_or(ReaderError::Evidence)?;
                let b = base["end_ms"].as_u64().ok_or(ReaderError::Evidence)?;
                if !c.evidence_ids.contains(owner) || !sources[owner.as_str()].covers(a, b) {
                    return Err(ReaderError::Evidence);
                }
                if self.with_replay {
                    write!(
                        file,
                        " <a data-start-ms=\"{a}\" data-end-ms=\"{b}\" href=\"video_{}.mp4#t={:.3},{:.3}\">播放所选原段</a>",
                        rev.video_sha256,
                        a as f64 / 1000.,
                        b as f64 / 1000.
                    )?;
                }
                for region in &visual.regions {
                    let ms = (region.timestamp_us as f64 / 1000.).round_ties_even() as u64;
                    if (a..=b).contains(&ms)
                        && rev
                            .base_records
                            .iter()
                            .filter(|r| {
                                let s = &r["segment"];
                                s["start_ms"]
                                    .as_u64()
                                    .zip(s["end_ms"].as_u64())
                                    .is_some_and(|(lo, hi)| (lo..=hi).contains(&ms))
                            })
                            .count()
                            == 1
                    {
                        renderer.region(file, region, [a, b])?;
                    }
                }
            }
            if display + renderer.semantic_bytes() > SOURCE_BUDGET {
                return Err(ReaderError::Budget);
            }
            writeln!(file, "</article>")?;
        }
        if display + renderer.semantic_bytes() != rev.display_bytes {
            return Err(ReaderError::Stage(
                "Published text, formulae and notices differ from the measured display budget",
            ));
        }
        writeln!(file, "<section><h2>原片引文</h2>")?;
        for s in &rev.sources {
            if self.with_replay {
                writeln!(
                    file,
                    "<a href=\"video_{}.mp4#t={:.3},{:.3}\">播放原片 {}–{}</a>",
                    rev.video_sha256,
                    s.start_ms as f64 / 1000.,
                    s.end_ms as f64 / 1000.,
                    time_label(s.start_ms),
                    time_label(s.end_ms)
                )?;
            }
            writeln!(
                file,
                "<details id=\"cite_{}\" data-start-ms=\"{}\" data-end-ms=\"{}\"><summary>{}–{}</summary><blockquote>{}</blockquote></details>",
                s.evidence_id,
                s.start_ms,
                s.end_ms,
                time_label(s.start_ms),
                time_label(s.end_ms),
                escape(&s.quote)
            )?;
        }
        writeln!(file, "</section></main></html>")?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn quote_at_another_time_cannot_back_a_display_passage() {
        let row = Source {
            evidence_id: "clip".into(),
            kind: "speech".into(),
            start_ms: 10,
            end_ms: 40,
            quote: "first second".into(),
            parts: vec![Part::Unit { index: 0 }, Part::Unit { index: 1 }],
        };
        let speech = json!({"units":[{"text":"first","start_ms":10,"end_ms":20},{"text":"second","start_ms":30,"end_ms":40}]});
        let mut support = Support {
            evidence_id: "clip".into(),
            text: "second".into(),
            start_ms: 30,
            end_ms: 40,
        };
        assert!(support.verified(&row, &speech));
        support.start_ms = 10;
        support.end_ms = 20;
        assert!(!support.verified(&row, &speech));
    }
}
