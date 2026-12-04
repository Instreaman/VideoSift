use super::ReaderError;
use crate::knowledge::MAX_INPUT_BYTES;
use crate::local_file::open_authorized;
use serde_json::{Value, json};
use std::io::Read;
use std::path::Path;

fn timestamp(value: &str) -> Option<u64> {
    let (clock, millis) = value.split_once('.')?;
    let mut parts = clock.rsplit(':');
    let second = parts.next()?;
    let minute = parts.next()?;
    let hour = parts.next().unwrap_or("00");
    if parts.next().is_some()
        || second.len() != 2
        || minute.len() != 2
        || hour.len() < 2
        || millis.len() != 3
        || ![hour, minute, second, millis]
            .iter()
            .all(|v| v.bytes().all(|b| b.is_ascii_digit()))
    {
        return None;
    }
    let h = hour.parse::<u64>().ok()?;
    let m = minute.parse::<u64>().ok()?;
    let s = second.parse::<u64>().ok()?;
    if h >= 24 || m >= 60 || s >= 60 {
        return None;
    }
    Some(((h * 60 + m) * 60 + s) * 1000 + millis.parse::<u64>().ok()?)
}

/// Read a plain WebVTT subtitle explicitly paired by the caller with the movie.
pub(crate) fn load(
    root: &Path,
    file: &Path,
    video: blake3::Hash,
    language: &str,
) -> Result<(Value, Vec<u8>), ReaderError> {
    let mut bytes = Vec::new();
    open_authorized(root, file)?
        .take((MAX_INPUT_BYTES + 1) as u64)
        .read_to_end(&mut bytes)?;
    parse(bytes, video, language)
}

pub(crate) fn parse(
    bytes: Vec<u8>,
    video: blake3::Hash,
    language: &str,
) -> Result<(Value, Vec<u8>), ReaderError> {
    if bytes.len() > MAX_INPUT_BYTES {
        return Err(ReaderError::Captions);
    }
    let text = std::str::from_utf8(&bytes).map_err(|_| ReaderError::Captions)?;
    let text = text.trim_start_matches('\u{feff}').replace("\r\n", "\n");
    let mut lines = text.lines();
    if lines.next() != Some("WEBVTT") || !lines.next().is_some_and(|l| l.trim().is_empty()) {
        return Err(ReaderError::Captions);
    }
    let mut segments = Vec::new();
    let mut lines = lines.peekable();
    while let Some(line) = lines.next() {
        if line.trim().is_empty() {
            continue;
        }
        let timing = if line.contains("-->") {
            line
        } else {
            lines.next().ok_or(ReaderError::Captions)?
        };
        let (start, end) = timing.split_once(" --> ").ok_or(ReaderError::Captions)?;
        let start = timestamp(start).ok_or(ReaderError::Captions)?;
        let end = timestamp(end).ok_or(ReaderError::Captions)?;
        let mut words = Vec::new();
        while lines.peek().is_some_and(|l| !l.trim().is_empty()) {
            let line = lines.next().expect("peeked cue text").trim();
            if line.contains("-->") {
                return Err(ReaderError::Captions);
            }
            words.push(line);
        }
        if start >= end || words.is_empty() || segments.len() == 10_000 {
            return Err(ReaderError::Captions);
        }
        segments.push(
            json!({"evidence_id":format!("cue_{:05}",segments.len()+1), "origin":"subtitle",
            "confidence":null,"start_ms":start,"end_ms":end,"text":words.join(" ")}),
        );
    }
    let transcript = json!({"protocol_version":"0.1.0","video_id":format!("video_{video}"),
        "task_id":format!("captions_{}",blake3::hash(&bytes)), "language":language,"segments":segments});
    if segments.is_empty() || !crate::contracts::valid_transcript(&transcript) {
        return Err(ReaderError::Captions);
    }
    Ok((transcript, bytes))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn clock_requires_digits_and_millisecond_precision() {
        assert_eq!(timestamp("00:03:25.005"), Some(205005));
        for bad in [
            "00:-1.125",
            "+0:01.001",
            "00:60.000",
            "00:01.2",
            "9999999999999999999:00:00.000",
        ] {
            assert_eq!(timestamp(bad), None);
        }
    }
}
