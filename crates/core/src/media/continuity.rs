use super::{Decoder, MediaError, MediaTools, StagedMedia, ffmpeg_input_at, runner, strings};
use serde_json::{Value, json};

impl MediaTools {
    /// Check each decoded presentation frame before joining evidence across a short interval.
    pub(crate) async fn continuous_clip(
        &self,
        media: &StagedMedia,
        stream: u32,
        packets: &[[u64; 2]],
        [start, end]: [u64; 2],
    ) -> Result<Value, MediaError> {
        let no = json!({"start_ms":start,"end_ms":end,"verified":false});
        if !(1..=20_000).contains(&end.saturating_sub(start)) {
            return Ok(no);
        }
        let spans: Vec<_> = packets
            .iter()
            .copied()
            .filter(|[a, b]| *b > start && *a < end)
            .collect();
        if spans.len() < 2
            || spans.len() > 2400
            || spans[0][0] > start
            || spans[spans.len() - 1][1] < end
            || spans
                .windows(2)
                .any(|w| w[1][0].saturating_sub(w[0][0]) > 180 || w[0][1] + 1 < w[1][0])
        {
            return Ok(no);
        }
        let first = spans[0][0];
        let last = spans[spans.len() - 1][0];
        let mut args = ffmpeg_input_at(
            media,
            "info",
            Decoder::Cpu,
            Some(first.saturating_sub(1000)),
        );
        args.insert(0, "-nostats".into());
        let filter = format!(
            "settb=1/1000,trim=start_pts={first}:end_pts={},scale=64:36:flags=area,format=gray,showinfo=checksum=0",
            last + 1
        );
        args.extend(strings([
            "-map",
            &format!("0:{stream}"),
            "-an",
            "-vf",
            &filter,
            "-fps_mode",
            "passthrough",
            "-threads",
            "1",
            "-f",
            "rawvideo",
            "pipe:1",
        ]));
        const PIXELS: usize = 64 * 36;
        let out = runner::capture(&self.ffmpeg, args, spans.len() * PIXELS, None).await?;
        let log = String::from_utf8_lossy(&out.stderr);
        let mut measured = log
            .lines()
            .filter(|line| line.starts_with("[Parsed_showinfo_"))
            .filter_map(|line| line.split_once(" pts:"))
            .map(|(_, v)| {
                v.split_whitespace()
                    .next()
                    .and_then(|s| s.parse::<u64>().ok())
            });
        if !measured.by_ref().eq(spans.iter().map(|s| Some(s[0])))
            || out.stdout.len() != spans.len() * PIXELS
        {
            return Ok(no);
        }
        let mut worst = 0;
        let mut area = 0;
        let mut drift = 0;
        let anchor = &out.stdout[..PIXELS];
        let mut previous = anchor;
        for frame in out.stdout.as_chunks::<PIXELS>().0.iter().skip(1) {
            let mut sum = 0;
            let mut changed = 0;
            let mut offset = 0;
            for ((v, p), a) in frame.iter().zip(previous).zip(anchor) {
                let diff = v.abs_diff(*p);
                sum += u32::from(diff);
                changed += u32::from(diff > 36);
                offset += u32::from(v.abs_diff(*a));
            }
            worst = worst.max(sum);
            area = area.max(changed);
            drift = drift.max(offset);
            previous = frame;
        }
        let norm = PIXELS as f64 * 255.;
        let worst = f64::from(worst) / norm;
        let area = f64::from(area) / PIXELS as f64;
        let drift = f64::from(drift) / norm;
        Ok(
            json!({"start_ms":start,"end_ms":end,"verified":worst<=0.065 && area<=0.16 && drift<=0.135,
            "decoded_frames":spans.len(),"first_pts_ms":first,"last_pts_ms":last,"max_adjacent_luma_change":worst,
            "max_changed_area":area,"max_distance_from_first":drift}),
        )
    }
}
