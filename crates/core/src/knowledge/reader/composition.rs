//! Bounded request/response loop for source evidence needed by the local reader.
use super::publication::{Publisher, Revision};
use super::{ReaderError, SOURCE_BUDGET, SpeechConfig};
use crate::media::observations::capture_input;
use crate::media::visual::VisualOutput;
use serde_json::{Value, json};
use std::collections::{BTreeMap, HashSet};
use std::path::Path;
use std::time::Duration;

#[derive(Default)]
pub(super) struct Attachments {
    pub(super) frames: BTreeMap<[u64; 2], Vec<u8>>,
    pub(super) clips: BTreeMap<[u64; 2], Value>,
    pub(super) labels: BTreeMap<[u64; 2], BTreeMap<String, Vec<u8>>>,
}
pub(super) async fn compose(
    cfg: &SpeechConfig<'_>,
    speech: &Value,
    visual: &VisualOutput,
    scratch: &Path,
    publisher: &Publisher<'_>,
    transcript: &Value,
) -> Result<(Revision, Attachments, super::Context), ReaderError> {
    let dir = tempfile::tempdir_in(scratch)?;
    let mut input = speech.clone();
    let context = super::Context::from_transcript(
        &serde_json::to_vec(transcript).expect("validated transcript"),
    )?;
    let mut header = context.as_json().clone();
    let fields = header.as_object_mut().expect("context object");
    fields.remove("evidence");
    fields.remove("total_segments");
    input["native_header"] = header;
    std::fs::write(
        dir.path().join("speech.json"),
        serde_json::to_vec(&input).expect("speech observations"),
    )?;
    let dst = dir.path().join("terminal");
    std::fs::create_dir(&dst)?;
    let mut source = serde_json::to_value(visual).expect("visual observations");
    source["region_frame_sha256"] = json!(visual.region_frames);
    let args = vec![
        "-I".into(),
        "-B".into(),
        cfg.worker_dir.join("reader_revision_job.py").into(),
        dir.path().as_os_str().into(),
    ];
    let mut terminal = BTreeMap::<[u64; 2], String>::new();
    let mut clips = BTreeMap::new();
    let mut labels = BTreeMap::new();
    let mut label_assets: BTreeMap<[u64; 2], BTreeMap<String, Vec<u8>>> = BTreeMap::new();
    loop {
        source["label_readings"] = Value::Array(labels.values().cloned().collect());
        source["continuous_clips"] = Value::Array(clips.values().cloned().collect());
        source["terminal_frames"] = Value::Array(
            terminal
                .iter()
                .map(|(span, h)| {
                    json!({"pts_ms":span[0],"end_ms":span[1],
            "video_sha256":speech["video_sha256"],"frame_sha256":h})
                })
                .collect(),
        );
        std::fs::write(
            dir.path().join("visual.json"),
            serde_json::to_vec(&source).expect("visual observations"),
        )?;
        let out = capture_input(
            cfg.python,
            args.clone(),
            1024 * 1024,
            None,
            Duration::from_secs(60),
            &[],
        )
        .await
        .map_err(|_| ReaderError::Stage("Source-bound reader composition failed"))?;
        let response: Value =
            serde_json::from_slice(&out.stdout).map_err(|_| ReaderError::Evidence)?;
        if let Some(request) = response.get("label_requests") {
            let targets: Vec<u64> =
                serde_json::from_value(request.clone()).map_err(|_| ReaderError::Evidence)?;
            let unique: HashSet<_> = targets.iter().collect();
            if targets.is_empty()
                || targets.len() > 4
                || targets.len() + labels.len() > 24
                || unique.len() != targets.len()
                || targets.iter().any(|s| labels.contains_key(s))
            {
                return Err(ReaderError::Evidence);
            }
            let config = crate::media::visual::LabelConfig {
                python: cfg.python,
                worker_dir: cfg.worker_dir,
                models: cfg.models,
                scratch: dir.path(),
            };
            let rows = publisher
                .tools
                .reader_labels(
                    publisher.media,
                    publisher.info,
                    publisher.stream,
                    &targets,
                    &config,
                )
                .await?;
            for row in rows {
                let t = row["target_ms"].as_u64().ok_or(ReaderError::Evidence)?;
                let span = [
                    row["pts_ms"].as_u64().ok_or(ReaderError::Evidence)?,
                    row["end_ms"].as_u64().ok_or(ReaderError::Evidence)?,
                ];
                let hash = row["frame_sha256"]
                    .as_str()
                    .filter(|s| s.len() == 64 && s.bytes().all(|c| c.is_ascii_hexdigit()))
                    .ok_or(ReaderError::Evidence)?;
                if !visual.packet_spans.contains(&span) {
                    return Err(ReaderError::Evidence);
                }
                let bytes = std::fs::read(dir.path().join("labels").join(format!("{hash}.jpg")))?;
                if bytes.len() > 8 * 1024 * 1024
                    || crate::media::observations::sha256(bytes.as_slice())? != hash
                {
                    return Err(ReaderError::Evidence);
                }
                label_assets
                    .entry(span)
                    .or_default()
                    .insert(hash.to_owned(), bytes);
                if !targets.contains(&t) || labels.insert(t, row).is_some() {
                    return Err(ReaderError::Evidence);
                }
            }
            if !targets.iter().all(|s| labels.contains_key(s)) {
                return Err(ReaderError::Evidence);
            }
            continue;
        }
        if let Some(request) = response.get("continuous_requests") {
            let spans: Vec<[u64; 2]> =
                serde_json::from_value(request.clone()).map_err(|_| ReaderError::Evidence)?;
            if spans.is_empty() || spans.len() > 32 || spans.len() + clips.len() > 256 {
                return Err(ReaderError::Budget);
            }
            for span in spans {
                if clips.contains_key(&span)
                    || span[1].saturating_sub(span[0]) > 20_000
                    || span[0] >= span[1]
                {
                    return Err(ReaderError::Evidence);
                }
                clips.insert(
                    span,
                    publisher
                        .tools
                        .continuous_clip(
                            publisher.media,
                            publisher.stream,
                            &visual.packet_spans,
                            span,
                        )
                        .await?,
                );
            }
            continue;
        }
        let Some(request) = response.get("terminal_requests") else {
            let records = response["base_records"]
                .as_array()
                .ok_or(ReaderError::Evidence)?;
            let expected = native_context(records, speech, transcript)
                .map_err(|err| err.at("Selected base quotation does not match the source units"))?;
            super::packet::check(&response, expected.as_json(), visual).map_err(|err| {
                err.at("Reader attachment inventory does not match its source packet")
            })?;
            let selected = super::packet::native_selection(&response, &expected, transcript)
                .map_err(|err| {
                    err.at("Native evidence selection or measured packet size does not match")
                })?;
            let revision: Revision =
                serde_json::from_value(response).map_err(|_| ReaderError::Evidence)?;
            let mut frames = BTreeMap::new();
            let mut total = 0usize;
            for (span, expected) in terminal {
                let bytes = std::fs::read(dst.join(format!("{}.jpg", span[0])))?;
                total += bytes.len();
                if total > super::IMAGE_BUDGET
                    || crate::media::observations::sha256(bytes.as_slice())? != expected
                {
                    return Err(ReaderError::Evidence);
                }
                frames.insert(span, bytes);
            }
            let attachments = Attachments {
                frames,
                clips,
                labels: label_assets,
            };
            revision.verify_sources(speech, visual, &attachments)?;
            return Ok((revision, attachments, selected));
        };
        let spans: Vec<[u64; 2]> =
            serde_json::from_value(request.clone()).map_err(|_| ReaderError::Evidence)?;
        let unique: HashSet<_> = spans.iter().collect();
        if !(1..=29).contains(&spans.len())
            || unique.len() != spans.len()
            || spans.len() + terminal.len() > 256
            || spans
                .iter()
                .any(|s| terminal.contains_key(s) || !visual.packet_spans.contains(s))
        {
            return Err(ReaderError::Evidence);
        }
        let hashes = publisher
            .tools
            .terminal_jpegs(
                publisher.media,
                publisher.info,
                publisher.stream,
                &spans,
                &dst,
            )
            .await?;
        if hashes.len() != spans.len() {
            return Err(ReaderError::Evidence);
        }
        terminal.extend(spans.into_iter().zip(hashes));
    }
}

fn native_context(
    records: &[Value],
    speech: &Value,
    transcript: &Value,
) -> Result<super::Context, ReaderError> {
    if records.is_empty() || records.len() > 32 {
        return Err(ReaderError::Evidence);
    }
    let units = speech["units"].as_array().ok_or(ReaderError::Evidence)?;
    let mut base = transcript.clone();
    let mut segments = Vec::with_capacity(records.len());
    for record in records {
        let segment = &record["segment"];
        let refs = record["source_unit_indices"]
            .as_array()
            .ok_or(ReaderError::Evidence)?;
        let mut quote = String::new();
        let mut previous = None;
        let mut range = None;
        for raw in refs {
            let i = raw
                .as_u64()
                .and_then(|n| usize::try_from(n).ok())
                .ok_or(ReaderError::Evidence)?;
            if previous.is_some_and(|j| j >= i) {
                return Err(ReaderError::Evidence);
            }
            let u = units.get(i).ok_or(ReaderError::Evidence)?;
            let (a, b) = (
                u["start_ms"].as_u64().ok_or(ReaderError::Evidence)?,
                u["end_ms"].as_u64().ok_or(ReaderError::Evidence)?,
            );
            if a >= b {
                return Err(ReaderError::Evidence);
            }
            if previous.is_some() {
                quote.push(' ');
            }
            quote.push_str(u["text"].as_str().ok_or(ReaderError::Evidence)?);
            if quote.len() > SOURCE_BUDGET {
                return Err(ReaderError::Budget);
            }
            let (first, end) = range.get_or_insert((a, b));
            if a < *first || b < *end {
                return Err(ReaderError::Evidence);
            }
            *end = b;
            previous = Some(i);
        }
        let (a, b) = range.ok_or(ReaderError::Evidence)?;
        if segment["start_ms"] != a || segment["end_ms"] != b || segment["text"] != quote {
            return Err(ReaderError::Evidence);
        }
        segments.push(segment.clone());
    }
    base["segments"] = json!(segments);
    let context =
        super::Context::from_transcript(&serde_json::to_vec(&base).expect("checked transcript"))?;
    let evidence = context.as_json()["evidence"]
        .as_array()
        .ok_or(ReaderError::Evidence)?;
    if evidence.len() != records.len() || evidence.iter().any(|s| s["text_truncated"] != false) {
        return Err(ReaderError::Budget);
    }
    Ok(context)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn reselection_requires_original_text_and_both_endpoints() {
        let segment = json!({"evidence_id":"source_a","origin":"subtitle","confidence":null,
            "text":"first second","start_ms":100,"end_ms":300});
        let transcript = json!({"protocol_version":"0.1.0","video_id":"video_a","task_id":"task_a","language":"en","segments":[]});
        let speech = json!({"units":[{"text":"first","start_ms":100,"end_ms":200},{"text":"second","start_ms":200,"end_ms":300}]});
        let good = json!({"segment":segment,"source_unit_indices":[0,1]});
        assert!(native_context(std::slice::from_ref(&good), &speech, &transcript).is_ok());
        for (key, value) in [
            ("end_ms", json!(301)),
            ("start_ms", json!(99)),
            ("text", json!("first third")),
        ] {
            let mut bad = good.clone();
            bad["segment"][key] = value;
            assert!(native_context(&[bad], &speech, &transcript).is_err());
        }
        let mut bad = good;
        bad["source_unit_indices"] = json!([0, 0]);
        assert!(native_context(&[bad], &speech, &transcript).is_err());
    }
}
