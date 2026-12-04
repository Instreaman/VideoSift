use super::ReaderError;
use serde::Deserialize;
use serde_json::Value;

/// Reconstruct a literal slice of adjacent original cues at its corroborated audio time.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Excerpt {
    first_cue: usize,
    last_cue: usize,
    start_byte: usize,
    end_byte: usize,
    first_word: usize,
    last_word: usize,
    alternate_first: usize,
    alternate_last: usize,
    start_ms: u64,
    end_ms: u64,
}

fn interval(value: &Value) -> Option<(u64, u64)> {
    let lo = value.get("start_ms")?.as_u64()?;
    let hi = value.get("end_ms")?.as_u64()?;
    (lo < hi).then_some((lo, hi))
}

struct Reading {
    raw: String,
    spelling: String,
    start_ms: u64,
    end_ms: u64,
}

const NUMBERS: [&str; 10] = [
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
];

/// Word segmentation and spoken numerals can differ across the two frozen ASR passes.
fn spelling(text: &str) -> Option<String> {
    if text.len() > 8192 {
        return None;
    }
    let lower = text.to_ascii_lowercase().replace('’', "'");
    let chars: Vec<_> = lower.chars().collect();
    let mut dst = String::new();
    let mut i = 0;
    while i < chars.len() {
        let c = chars[i];
        if c.is_ascii_alphabetic() {
            let first = i;
            while i < chars.len() && chars[i].is_ascii_alphabetic() {
                i += 1;
            }
            let word: String = chars[first..i].iter().collect();
            match word.as_str() {
                "zeros" | "zeroes" => dst.push('0'),
                w => {
                    if let Some(n) = NUMBERS.iter().position(|&s| s == w) {
                        dst.push(char::from(b'0' + n as u8));
                    } else {
                        dst.push_str(w);
                    }
                }
            }
            continue;
        } else if c.is_ascii_digit() {
            dst.push(c);
            if chars.get(i + 1) == Some(&'\'')
                && chars.get(i + 2) == Some(&'s')
                && chars.get(i + 3).is_none_or(|c| !c.is_ascii_alphanumeric())
            {
                i += 2;
            }
        } else if c == '-' || c == '−' {
            if chars[i + 1..]
                .iter()
                .find(|c| !c.is_whitespace())
                .is_some_and(char::is_ascii_digit)
            {
                dst.push_str("minus");
            } else if c == '−' {
                return None;
            }
        } else if !c.is_whitespace() && !".,?!;:'()".contains(c) {
            return None;
        }
        i += 1;
    }
    (!dst.is_empty()).then_some(dst)
}

fn reading(speech: &Value, alternate: bool, first: usize, last: usize) -> Option<Reading> {
    if first > last || last - first >= 128 {
        return None;
    }
    let key = if alternate {
        "alternate_words"
    } else {
        "words"
    };
    let rows = speech["observations"]["observations"]
        .get(key)?
        .as_array()?
        .get(first..=last)?;
    let mut raw = String::new();
    let mut lo = None;
    let mut hi = 0;
    for row in rows {
        let word = row.get(0)?.as_str()?;
        let a = row.get(1)?.as_u64()?;
        let b = row.get(2)?.as_u64()?;
        if word.trim().is_empty() || a >= b || b < hi || raw.len() + word.len() + 1 > 8192 {
            return None;
        }
        lo.get_or_insert(a);
        hi = b;
        raw.push(' ');
        raw.push_str(word);
    }
    Some(Reading {
        spelling: spelling(&raw)?,
        raw,
        start_ms: lo?,
        end_ms: hi,
    })
}

impl Excerpt {
    pub(super) fn resolve(&self, speech: &Value) -> Result<(String, u64, u64), ReaderError> {
        self.bound(speech).ok_or(ReaderError::Evidence)
    }
    fn literal(&self, speech: &Value) -> Option<String> {
        if self.first_cue > self.last_cue
            || self.last_cue - self.first_cue >= 8
            || self.start_ms >= self.end_ms
        {
            return None;
        }
        let cues = speech["transcript"]["segments"]
            .as_array()?
            .get(self.first_cue..=self.last_cue)?;
        let mut raw = String::new();
        let mut previous = 0u64;
        let mut last_offset = 0;
        for (i, cue) in cues.iter().enumerate() {
            let (a, b) = interval(cue)?;
            if (i > 0 && (a > previous.saturating_add(650) || b < previous))
                || self.end_ms < a
                || self.start_ms > b && i + 1 == cues.len()
            {
                return None;
            }
            previous = b;
            let text = cue["text"].as_str()?.trim();
            if i == 0 && self.start_byte >= text.len() || raw.len() + text.len() + 1 > 65536 {
                return None;
            }
            if i > 0 {
                raw.push(' ');
            }
            last_offset = raw.len();
            raw.push_str(text);
        }
        if self.end_byte <= last_offset {
            return None;
        }
        Some(raw.get(self.start_byte..self.end_byte)?.to_owned())
    }
    fn bound(&self, speech: &Value) -> Option<(String, u64, u64)> {
        let actual = self.literal(speech)?;
        let check = spelling(&actual)?;
        let a = reading(speech, false, self.first_word, self.last_word)?;
        let b = reading(speech, true, self.alternate_first, self.alternate_last)?;
        if check != a.spelling
            || check != b.spelling
            || a.start_ms.abs_diff(b.start_ms) > 650
            || a.end_ms.abs_diff(b.end_ms) > 650
            || [a, b].iter().any(|r| {
                r.start_ms.abs_diff(self.start_ms) > 650 || r.end_ms.abs_diff(self.end_ms) > 650
            })
        {
            return None;
        }
        Some((actual.to_owned(), self.start_ms, self.end_ms))
    }
}

fn tokens(text: &str) -> Option<Vec<String>> {
    if text.len() > 8192 || !text.is_ascii() {
        return None;
    }
    let lower = text.to_ascii_lowercase();
    let input = lower.as_bytes();
    let mut result = Vec::new();
    let mut i = 0;
    while i < input.len() {
        let b = input[i];
        let start = i;
        i += 1;
        if b.is_ascii_alphabetic() {
            while i < input.len() && input[i].is_ascii_alphabetic() {
                i += 1;
            }
            let atom = &lower[start..i];
            result.push(
                NUMBERS
                    .iter()
                    .position(|&w| w == atom)
                    .map_or_else(|| atom.to_owned(), |n| n.to_string()),
            );
        } else if b.is_ascii_digit() {
            while i < input.len() && input[i].is_ascii_digit() {
                i += 1;
            }
            result.push(lower[start..i].to_owned());
        } else if b"(),_".contains(&b) {
            result.push(lower[start..i].to_owned());
        } else if !b.is_ascii_whitespace() {
            return None;
        }
    }
    Some(result)
}

fn compact_caption(text: &str) -> Option<Vec<String>> {
    let terms = tokens(text.trim().strip_suffix('.')?)?;
    let mut result = Vec::new();
    let mut i = 0;
    let mut changed = false;
    while i < terms.len() {
        let wrap = terms[i] == "(";
        if wrap {
            i += 1;
        }
        let name = terms.get(i)?;
        if name.len() == 1
            && name.as_bytes()[0].is_ascii_alphabetic()
            && terms.get(i + 1).is_some_and(|v| v == "sub" || v == "_")
        {
            let under = terms[i + 1] == "_";
            let j = i + 2 + usize::from(under);
            let a = terms.get(j)?;
            let b = terms.get(j + 2)?;
            if under && terms.get(i + 2)? != "("
                || terms.get(j + 1)? != ","
                || [a, b]
                    .iter()
                    .any(|v| v.len() != 1 || !v.as_bytes()[0].is_ascii_digit())
            {
                return None;
            }
            let mut next = j + 3;
            for _ in 0..usize::from(under) + usize::from(wrap) {
                if terms.get(next)? != ")" {
                    return None;
                }
                next += 1;
            }
            result.extend([name.clone(), "sub".to_string(), format!("{a}{b}")]);
            i = next;
            changed = true;
        } else {
            if wrap || !name.as_bytes().iter().all(u8::is_ascii_alphanumeric) {
                return None;
            }
            result.push(name.clone());
            i += 1;
        }
    }
    changed.then_some(result)
}

impl Excerpt {
    pub(super) fn resolve_compact(
        &self,
        speech: &Value,
    ) -> Result<(String, u64, u64), ReaderError> {
        self.bound_compact(speech).ok_or(ReaderError::Evidence)
    }
    fn bound_compact(&self, speech: &Value) -> Option<(String, u64, u64)> {
        let original = self.literal(speech)?;
        let wanted = compact_caption(&original)?;
        let first = reading(speech, false, self.first_word, self.last_word)?;
        let other = reading(speech, true, self.alternate_first, self.alternate_last)?;
        if (first.start_ms, first.end_ms) != (self.start_ms, self.end_ms)
            || first.start_ms.abs_diff(other.start_ms) > 1700
            || first.end_ms.abs_diff(other.end_ms) > 1700
            || tokens(&first.raw)? != wanted
            || tokens(&other.raw)? != wanted
        {
            return None;
        }
        Some((
            format!("{}.", wanted.join(" ")),
            first.start_ms,
            first.end_ms,
        ))
    }
}

/// An existing subtitle unit whose beginning was clipped in one ASR window.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct RetimedUnit {
    index: usize,
    alternate: bool,
    first: usize,
    last: usize,
    first_word: usize,
    last_word: usize,
    alternate_first: usize,
    alternate_last: usize,
}
impl RetimedUnit {
    pub(super) fn resolve(&self, speech: &Value) -> Result<(String, u64, u64), ReaderError> {
        self.bound(speech).ok_or(ReaderError::Evidence)
    }
    fn bound(&self, speech: &Value) -> Option<(String, u64, u64)> {
        let u = speech["units"].get(self.index)?;
        let (lo, hi) = interval(u)?;
        let literal = u["text"].as_str()?;
        let full = reading(speech, self.alternate, self.first, self.last)?;
        let first = reading(speech, false, self.first_word, self.last_word)?;
        let other = reading(speech, true, self.alternate_first, self.alternate_last)?;
        let term = first.spelling.as_str();
        if !matches!(
            term,
            "2factors"
                | "2addends"
                | "2summands"
                | "bothfactors"
                | "bothaddends"
                | "bothsummands"
                | "productof"
                | "sumof"
        ) || spelling(literal)? != full.spelling
            || !full.spelling.contains(term)
            || term != other.spelling
            || full.start_ms >= lo
            || lo - full.start_ms > 2300
            || hi.abs_diff(full.end_ms) > 650
            || first.start_ms.abs_diff(other.start_ms) > 550
            || [first, other].iter().any(|r| {
                r.start_ms < full.start_ms.saturating_sub(650) || r.end_ms > hi.saturating_add(650)
            })
        {
            return None;
        }
        Some((literal.to_owned(), full.start_ms, hi))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn source() -> Value {
        json!({
            "transcript":{"segments":[
                {"start_ms":10,"end_ms":650,"text":"Therefore, the reading"},
                {"start_ms":650,"end_ms":1300,"text":"is (1, -2, 5)."}
            ]},
            "units":[{"start_ms":300,"end_ms":550,"text":"Each term has two factors."}],
            "observations":{"observations":{
                "words":[["the",300,450],["reading",450,600],["is1",670,700],["minus25",702,1100],["two",420,480],["factors",482,550]],
                "alternate_words":[["the",290,440],["reading",445,595],["is1",675,710],["minus25",714,1105],
                              ["each",100,150],["term",150,220],["has",250,300],["two",421,482],["factors",484,552]]
            }}
        })
    }

    #[test]
    fn compact_subscripts_need_single_digits_and_separate_agreeing_word_tokens() {
        let caption = "(x sub 1,1) plus 2(y sub 2,1).";
        let words = json!([
            ["x", 0, 100],
            ["sub11", 100, 250],
            ["plus2", 260, 420],
            ["y", 430, 500],
            ["sub21", 510, 700]
        ]);
        let mut source = json!({"transcript":{"segments":[{"start_ms":0,"end_ms":750,"text":caption}]},
                           "observations":{"observations":{"words":words,"alternate_words":words}}});
        let proof = Excerpt {
            first_cue: 0,
            last_cue: 0,
            start_byte: 0,
            end_byte: caption.len(),
            first_word: 0,
            last_word: 4,
            alternate_first: 0,
            alternate_last: 4,
            start_ms: 0,
            end_ms: 700,
        };
        assert_eq!(
            proof.resolve_compact(&source).unwrap().0,
            "x sub 11 plus 2 y sub 21."
        );
        source["observations"]["observations"]["words"][1][0] = json!("sub1 1");
        assert!(proof.resolve_compact(&source).is_err());
        assert!(compact_caption("x sub 1,11.").is_none());
        assert!(compact_caption("(x sub 2,1) / 2.").is_none());
    }

    #[test]
    fn excerpt_checks_both_word_streams_and_literal_cue_bytes() {
        let proof = Excerpt {
            first_cue: 0,
            last_cue: 1,
            start_byte: 11,
            end_byte: 37,
            first_word: 0,
            last_word: 3,
            alternate_first: 0,
            alternate_last: 3,
            start_ms: 290,
            end_ms: 1105,
        };
        let mut media = source();
        assert_eq!(
            proof.resolve(&media).unwrap().0,
            "the reading is (1, -2, 5)."
        );
        media["observations"]["observations"]["alternate_words"][3][0] = json!("minus24");
        assert!(proof.resolve(&media).is_err());
        let mut media = source();
        media["transcript"]["segments"][0]["text"] = json!("Therefore, the red flag");
        assert!(proof.resolve(&media).is_err());
        let mut proof = proof;
        proof.end_ms = 3000;
        assert!(proof.resolve(&source()).is_err());
    }

    #[test]
    fn retiming_needs_the_whole_definition_and_both_operand_readings() {
        let proof = RetimedUnit {
            index: 0,
            alternate: true,
            first: 4,
            last: 8,
            first_word: 4,
            last_word: 5,
            alternate_first: 7,
            alternate_last: 8,
        };
        let mut media = source();
        assert_eq!(
            proof.resolve(&media).unwrap(),
            ("Each term has two factors.".into(), 100, 550)
        );
        media["observations"]["observations"]["words"][4][0] = json!("three");
        assert!(proof.resolve(&media).is_err());
        let mut media = source();
        media["observations"]["observations"]["alternate_words"][5][0] = json!("object");
        assert!(proof.resolve(&media).is_err());
    }
}
