//! Validate the compact, lossless evidence inventory before publishing a reader.
use super::{ReaderError, SOURCE_BUDGET};
use crate::media::visual::VisualOutput;
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use serde_json::{Value, json};
use std::collections::HashMap;

fn rows(v: &Value) -> Result<&Vec<Value>, ReaderError> {
    v.as_array().ok_or(ReaderError::Evidence)
}

fn digest(s: &str) -> Result<String, ReaderError> {
    if s.len() != 64 || !s.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(ReaderError::Evidence);
    }
    let raw = (0..64)
        .step_by(2)
        .map(|i| u8::from_str_radix(&s[i..i + 2], 16))
        .collect::<Result<Vec<_>, _>>()
        .map_err(|_| ReaderError::Evidence)?;
    Ok(URL_SAFE_NO_PAD.encode(raw))
}

fn frame_extras(f: &Value) -> Result<Value, ReaderError> {
    let mut extra = serde_json::Map::new();
    for (k, v) in f.as_object().ok_or(ReaderError::Evidence)? {
        match k.as_str() {
            "evidence_id" | "pts_ms" | "end_ms" | "frame_sha256" => {}
            "crop_sha256" => {
                extra.insert(
                    k.clone(),
                    json!(digest(v.as_str().ok_or(ReaderError::Evidence)?)?),
                );
            }
            "bbox" | "clip" | "notice" => {
                extra.insert(k.clone(), v.clone());
            }
            _ => return Err(ReaderError::Evidence),
        }
    }
    Ok(if extra.is_empty() {
        Value::Null
    } else {
        Value::Object(extra)
    })
}

/// Check copied passages against the same card's authenticated UTF-8 source text.
/// Consume the expected literal as a stream to bound expansion by its original length.
fn check_literal(
    wire: &Value,
    literal: &Value,
    card: &Value,
    sources: &[Value],
) -> Result<(), ReaderError> {
    if wire == literal && (literal.is_string() || literal.is_null()) {
        return Ok(());
    }
    let parts = rows(wire)?;
    if parts.first() != Some(&json!("source_slices"))
        || serde_json::to_vec(wire).expect("JSON").len()
            >= serde_json::to_vec(literal).expect("JSON").len()
    {
        return Err(ReaderError::Evidence);
    }
    let mut remaining = literal.as_str().ok_or(ReaderError::Evidence)?;
    let mut copied = false;
    for part in &parts[1..] {
        let fragment = if let Some(s) = part.as_str() {
            s
        } else {
            let cells = rows(part)?;
            let [i, offset, len] = cells.as_slice() else {
                return Err(ReaderError::Evidence);
            };
            let num = |v: &Value| {
                v.as_u64()
                    .and_then(|v| usize::try_from(v).ok())
                    .ok_or(ReaderError::Evidence)
            };
            let row = sources.get(num(i)?).ok_or(ReaderError::Evidence)?;
            if !rows(&card["support"])?
                .iter()
                .any(|s| s["evidence_id"] == row["evidence_id"])
            {
                return Err(ReaderError::Evidence);
            }
            let (start, len) = (num(offset)?, num(len)?);
            let end = start
                .checked_add(len)
                .filter(|_| len > 0)
                .ok_or(ReaderError::Evidence)?;
            copied = true;
            row["quote"]
                .as_str()
                .and_then(|s| s.get(start..end))
                .ok_or(ReaderError::Evidence)?
        };
        remaining = remaining
            .strip_prefix(fragment)
            .ok_or(ReaderError::Evidence)?;
    }
    if copied && remaining.is_empty() {
        Ok(())
    } else {
        Err(ReaderError::Evidence)
    }
}

pub(super) fn check(
    response: &Value,
    native: &Value,
    visual: &VisualOutput,
) -> Result<(), ReaderError> {
    let source = rows(&response["sources"])?;
    let cards = rows(&response["cards"])?;
    if source.is_empty() || source.len() > 32 || cards.is_empty() {
        return Err(ReaderError::Evidence);
    }
    let wire = &response["wire"];
    let mut expected = native.clone();
    expected["total_segments"] = json!(source.len());
    let mut index = HashMap::new();
    let mut columns = Vec::with_capacity(source.len());
    let uniform = source.iter().all(|s| s["kind"] == source[0]["kind"]);
    for (i, s) in source.iter().enumerate() {
        let id = s["evidence_id"].as_str().ok_or(ReaderError::Evidence)?;
        let a = s["start_ms"].as_u64().ok_or(ReaderError::Evidence)?;
        let b = s["end_ms"].as_u64().ok_or(ReaderError::Evidence)?;
        if b <= a || index.insert(id, (i, a, b)).is_some() {
            return Err(ReaderError::Evidence);
        }
        let mut cells = vec![json!(id), json!(a), json!(b - a), s["quote"].clone()];
        if !uniform {
            cells.push(s["kind"].clone());
        }
        columns.push(cells);
    }
    expected["evidence"] = json!({"codec":"columns-r13","rows":columns});
    if uniform {
        expected["evidence"]["kind"] = source[0]["kind"].clone();
    }
    let lookup = |v: &Value| {
        index
            .get(v.as_str().ok_or(ReaderError::Evidence)?)
            .copied()
            .ok_or(ReaderError::Evidence)
    };
    let mut table = Vec::new();
    let mut by_id = HashMap::new();
    for (ci, c) in cards.iter().enumerate() {
        if by_id
            .insert(
                c["knowledge_item_id"]
                    .as_str()
                    .ok_or(ReaderError::Evidence)?,
                (ci, c),
            )
            .is_some()
        {
            return Err(ReaderError::Evidence);
        }
        for f in rows(&c["figures"])? {
            let (si, lo, hi) = lookup(&f["evidence_id"])?;
            let a = f["pts_ms"].as_u64().ok_or(ReaderError::Evidence)?;
            let b = f["end_ms"].as_u64().ok_or(ReaderError::Evidence)?;
            if a < lo || b > hi || a >= b {
                return Err(ReaderError::Evidence);
            }
            table.push(json!([
                0,
                si,
                ci,
                a - lo,
                b - a,
                digest(f["frame_sha256"].as_str().ok_or(ReaderError::Evidence)?)?,
                frame_extras(f)?
            ]));
        }
    }
    for r in &visual.regions {
        let ms = (r.timestamp_us as f64 / 1000.).round_ties_even() as u64;
        let mut owners = rows(&native["evidence"])?
            .iter()
            .enumerate()
            .filter(|(_, s)| {
                s["start_ms"]
                    .as_u64()
                    .zip(s["end_ms"].as_u64())
                    .is_some_and(|(a, b)| (a..=b).contains(&ms))
            });
        let (base_n, base) = owners.next().ok_or(ReaderError::Evidence)?;
        if owners.next().is_some() {
            return Err(ReaderError::Evidence);
        }
        let initial = base["evidence_id"].as_str().ok_or(ReaderError::Evidence)?;
        let (si, _, _) = lookup(&response["aliases"][initial])?;
        let (ci, c) = by_id
            .get(format!("item_{}", base_n + 1).as_str())
            .ok_or(ReaderError::Evidence)?;
        if !rows(&c["evidence_ids"])?.contains(&source[si]["evidence_id"]) {
            return Err(ReaderError::Evidence);
        }
        table.push(json!([
            1,
            si,
            ci,
            r.timestamp_us,
            r.box_xyxy,
            digest(&r.crop_sha256)?,
            digest(&r.crop_rgb_sha256)?,
            r.model_input_sha256.as_deref().map(digest).transpose()?
        ]));
    }
    if !table.is_empty() {
        let encoded = wire["frame_table_z85"]
            .as_str()
            .ok_or(ReaderError::Evidence)?;
        if compressed_table(encoded)? != Value::Array(table) {
            return Err(ReaderError::Evidence);
        }
        expected["frame_table_z85"] = json!(encoded);
    }
    let mut steps = Vec::new();
    for rec in rows(&response["revision_records"])? {
        let card_id = rec["card"].as_str().ok_or(ReaderError::Evidence)?;
        let (_, card) = by_id.get(card_id).ok_or(ReaderError::Evidence)?;
        let mut support = Vec::new();
        for p in rows(&rec["support"])? {
            let (si, lo, hi) = lookup(&p["evidence_id"])?;
            let a = p["start_ms"].as_u64().ok_or(ReaderError::Evidence)?;
            let b = p["end_ms"].as_u64().ok_or(ReaderError::Evidence)?;
            if a < lo
                || b > hi
                || a >= b
                || !rows(&card["support"])?.iter().any(|v| {
                    v["evidence_id"] == p["evidence_id"] && v["start_ms"] == a && v["end_ms"] == b
                })
            {
                return Err(ReaderError::Evidence);
            }
            support.push(json!([si, a, b]));
        }
        for fi in rows(&rec["figures"])? {
            if fi
                .as_u64()
                .is_none_or(|i| i >= rows(&card["figures"]).map_or(0, Vec::len) as u64)
            {
                return Err(ReaderError::Evidence);
            }
        }
        for span in rows(&rec["spans"])? {
            let clocks = rows(span)?;
            let a = clocks
                .first()
                .and_then(Value::as_u64)
                .ok_or(ReaderError::Evidence)?;
            let b = clocks
                .get(1)
                .and_then(Value::as_u64)
                .ok_or(ReaderError::Evidence)?;
            if !(2..=3).contains(&clocks.len())
                || a >= b
                || !rows(&card["evidence_ids"])?
                    .iter()
                    .any(|id| lookup(id).is_ok_and(|(_, lo, hi)| lo <= a && b <= hi))
            {
                return Err(ReaderError::Evidence);
            }
        }
        if rec["text"]
            .as_str()
            .is_some_and(|t| !card["body"].as_str().is_some_and(|body| body.contains(t)))
            || (card["count_review_question"] == true
                && !rec["question"].is_null()
                && rec["question"] != card["question"]
                && !card["revisions"]
                    .as_array()
                    .is_some_and(|stages| stages.iter().any(|r| r["question"] == card["question"])))
        {
            return Err(ReaderError::Evidence);
        }
        let literal = &wire["revision_steps"][steps.len()][5];
        check_literal(literal, &rec["text"], card, source)?;
        steps.push(json!([
            card_id,
            rec["kind"],
            support,
            rec["figures"],
            rec["spans"],
            literal,
            rec["question"]
        ]));
    }
    if !steps.is_empty() {
        expected["revision_steps"] = json!(steps);
    }
    if *wire != expected {
        return Err(ReaderError::Stage(
            "Compact reader inventory disagrees with the authenticated sources or rendered notes",
        ));
    }
    Ok(())
}

pub(super) fn native_selection(
    response: &Value,
    original: &super::Context,
    transcript: &Value,
) -> Result<super::Context, ReaderError> {
    let base = original.as_json();
    let raw = rows(&response["native_segments"])?;
    if raw.is_empty() || raw.len() > 32 {
        return Err(ReaderError::Budget);
    }
    let initial = rows(&response["base_records"])?;
    let sources = rows(&response["sources"])?;
    for span in raw {
        if initial.iter().any(|r| r["segment"] == *span) {
            continue;
        }
        if !sources.iter().any(|s| {
            s["kind"] == "speech"
                && s["evidence_id"] == span["evidence_id"]
                && s["quote"] == span["text"]
                && s["start_ms"] == span["start_ms"]
                && s["end_ms"] == span["end_ms"]
        }) {
            return Err(ReaderError::Evidence);
        }
        let origin = initial
            .iter()
            .map(|r| &r["segment"])
            .find(|s| s["evidence_id"] == span["evidence_id"])
            .and_then(|s| s["origin"].as_str())
            .unwrap_or("asr");
        if span["origin"] != origin || !span["confidence"].is_null() {
            return Err(ReaderError::Evidence);
        }
    }
    let mut doc = transcript.clone();
    doc["segments"] = json!(raw);
    let selected = super::Context::from_transcript(&serde_json::to_vec(&doc).expect("transcript"))?;
    let current = selected.as_json();
    if rows(&current["evidence"])?.len() != raw.len()
        || rows(&current["evidence"])?
            .iter()
            .any(|r| r["text_truncated"] != false)
    {
        return Err(ReaderError::Budget);
    }
    let bytes = |v: &Value| serde_json::to_vec(v).expect("source inventory").len();
    let wire = &response["wire"];
    let mut plain = wire.clone();
    plain
        .as_object_mut()
        .ok_or(ReaderError::Evidence)?
        .retain(|k, _| base.get(k).is_some());
    let (size, native, typed) = (bytes(wire), bytes(current), bytes(&plain));
    let stages = rows(&response["meter_stages"])?;
    if stages.len() < 2 || stages.len() > 16 || stages[0]["stage"] != 2 {
        return Err(ReaderError::Evidence);
    }
    let mut last_charge = None;
    let mut last_wire = 0;
    let mut typed_base = base.clone();
    typed_base["evidence"] = json!(
        rows(&base["evidence"])?
            .iter()
            .map(|s| json!({
                "evidence_id":s["evidence_id"],"start_ms":s["start_ms"],"end_ms":s["end_ms"],
                "quote":s["text"],"kind":"speech"
            }))
            .collect::<Vec<_>>()
    );
    for m in stages {
        let read = |k: &str| {
            m[k].as_u64()
                .and_then(|v| usize::try_from(v).ok())
                .filter(|v| *v <= SOURCE_BUDGET)
                .ok_or(ReaderError::Budget)
        };
        let (w, n, c, t, d) = (
            read("wire")?,
            read("native")?,
            read("conservative")?,
            read("typed")?,
            read("display")?,
        );
        if last_charge.is_none()
            && (n != bytes(base) || c != w.max(n + w.saturating_sub(bytes(&typed_base))))
        {
            return Err(ReaderError::Evidence);
        }
        if t > w
            || c < w.max(n)
            || last_charge.is_some_and(|p: usize| c < p + w.saturating_sub(last_wire))
        {
            return Err(ReaderError::Evidence);
        }
        last_charge = Some(c);
        last_wire = w;
        if m["stage"] == "final"
            && (size != w
                || native != n
                || typed != t
                || response["display_bytes"] != d
                || c < n + if base == current { 0 } else { w - t })
        {
            return Err(ReaderError::Evidence);
        }
    }
    if stages.last().is_none_or(|m| m["stage"] != "final") {
        return Err(ReaderError::Evidence);
    }
    Ok(selected)
}

/// RFC 1924 alphabet used by Python's b85encode, including its partial last group.
fn compressed_table(encoded: &str) -> Result<Value, ReaderError> {
    const ALPHABET: &[u8; 85] =
        b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz!#$%&()*+-;<=>?@^_`{|}~";
    if encoded.is_empty() || encoded.len() > SOURCE_BUDGET || encoded.len() % 5 == 1 {
        return Err(ReaderError::Evidence);
    }
    let mut digits = [u8::MAX; 256];
    for (i, b) in ALPHABET.iter().enumerate() {
        digits[*b as usize] = i as u8;
    }
    let mut compressed = Vec::with_capacity(encoded.len());
    for chunk in encoded.as_bytes().chunks(5) {
        let mut group = 0u64;
        for digit in chunk
            .iter()
            .copied()
            .chain(std::iter::repeat_n(b'~', 5 - chunk.len()))
        {
            let d = digits[digit as usize];
            if d == u8::MAX {
                return Err(ReaderError::Evidence);
            }
            group = group * 85 + u64::from(d);
        }
        let word = u32::try_from(group)
            .map_err(|_| ReaderError::Evidence)?
            .to_be_bytes();
        compressed.extend_from_slice(&word[..chunk.len() - 1]);
    }
    let json = miniz_oxide::inflate::decompress_to_vec_zlib_with_limit(&compressed, 256 * 1024)
        .map_err(|_| ReaderError::Evidence)?;
    serde_json::from_slice(&json).map_err(|_| ReaderError::Evidence)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn source_slices_bind_exact_bytes_and_card_owner() {
        let body = "事实".repeat(24);
        let literal = json!(format!("({body})"));
        let refs = vec![json!({"evidence_id":"one","quote":format!("例{body}")})];
        let card = json!({"support":[{"evidence_id":"one"}]});
        let wire = |i: usize, start: usize, len: usize| {
            json!(["source_slices", "(", [i, start, len], ")"])
        };
        assert!(check_literal(&wire(0, 3, body.len()), &literal, &card, &refs).is_ok());
        for bad in [
            wire(1, 3, body.len()),
            wire(0, 1, body.len()),
            wire(0, 3, 0),
            wire(0, 3, usize::MAX),
        ] {
            assert!(check_literal(&bad, &literal, &card, &refs).is_err());
        }
        assert!(
            check_literal(
                &wire(0, 3, body.len()),
                &literal,
                &json!({"support":[]}),
                &refs
            )
            .is_err()
        );
    }

    #[test]
    fn bounded_table_checks_alphabet_compression_and_json() {
        assert_eq!(
            compressed_table("c$|xlHq<fFQ7X<aElN&Rij4&TC-DUV").unwrap(),
            serde_json::json!([[1, 2, "source"]])
        );
        for invalid in ["", "0", "~~~~~", "c$|x:", "00000"] {
            assert!(compressed_table(invalid).is_err());
        }
    }
}
