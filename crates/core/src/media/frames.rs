use super::{MediaError, MediaWindow, runner::ToolOutput, seconds};

pub const FRAME_WIDTH: usize = 320;
pub const FRAME_HEIGHT: usize = 180;
pub(super) const FRAME_BYTES: usize = FRAME_WIDTH * FRAME_HEIGHT * 3;

/// A bounded RGB frame on the source media timeline.
pub struct Frame {
    pub evidence_id: String,
    pub timestamp_ms: u64,
    pub rgb: Vec<u8>,
}

pub(super) fn filter(window: MediaWindow) -> String {
    format!(
        "trim=start={}:end={},select='isnan(prev_selected_t)+gte(t-prev_selected_t,0.5)',\
        scale={FRAME_WIDTH}:{FRAME_HEIGHT}:force_original_aspect_ratio=decrease,\
        pad={FRAME_WIDTH}:{FRAME_HEIGHT}:(ow-iw)/2:(oh-ih)/2,\
        format=rgb24,settb=1/1000,showinfo=checksum=0",
        seconds(window.start_ms),
        seconds(window.end_ms()),
    )
}

pub(super) fn select(
    output: ToolOutput,
    window: MediaWindow,
    source: blake3::Hash,
) -> Result<Vec<Frame>, MediaError> {
    if output.stdout.is_empty() || !output.stdout.len().is_multiple_of(FRAME_BYTES) {
        return Err(MediaError::InvalidOutput);
    }
    let stderr = String::from_utf8_lossy(&output.stderr);
    let stamps = stderr.lines().filter_map(|line| {
        let (_, field) = line.split_once(" pts:")?;
        line.starts_with("[Parsed_showinfo_").then_some(field)
    });
    let mut stamps = stamps.peekable();
    let mut selected: Vec<Frame> = Vec::new();
    let mut last = None;
    for rgb in output.stdout.as_chunks::<FRAME_BYTES>().0 {
        let stamp: u64 = stamps
            .next()
            .and_then(|field| field.split_whitespace().next())
            .and_then(|stamp| stamp.parse().ok())
            .ok_or(MediaError::InvalidOutput)?;
        if stamp < window.start_ms || stamp >= window.end_ms() || last.is_some_and(|v| stamp <= v) {
            return Err(MediaError::InvalidOutput);
        }
        last = Some(stamp);
        if selected.last().is_none_or(|frame| changed(&frame.rgb, rgb)) {
            let mut id = blake3::Hasher::new();
            id.update(source.as_bytes());
            id.update(&stamp.to_le_bytes());
            id.update(rgb);
            selected.push(Frame {
                evidence_id: format!("frame_{}", id.finalize().to_hex()),
                timestamp_ms: stamp,
                rgb: rgb.to_vec(),
            });
        }
    }
    if stamps.peek().is_some() {
        return Err(MediaError::InvalidOutput);
    }
    Ok(selected)
}

// Count changed pixels per tile so a small region can trigger selection even
// when global frame differences are negligible.
fn changed(previous: &[u8], next: &[u8]) -> bool {
    const TILE: usize = 16;
    for y in (0..FRAME_HEIGHT).step_by(TILE) {
        for x in (0..FRAME_WIDTH).step_by(TILE) {
            let mut pixels = 0;
            for row in y..(y + TILE).min(FRAME_HEIGHT) {
                for column in x..(x + TILE).min(FRAME_WIDTH) {
                    let offset = (row * FRAME_WIDTH + column) * 3;
                    let delta: u16 = (0..3)
                        .map(|channel| {
                            u16::from(previous[offset + channel].abs_diff(next[offset + channel]))
                        })
                        .sum();
                    pixels += usize::from(delta >= 72);
                }
            }
            if pixels >= 6 {
                return true;
            }
        }
    }
    false
}
