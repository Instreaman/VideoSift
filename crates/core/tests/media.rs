use std::path::{Path, PathBuf};
use std::process::Command;

use tempfile::TempDir;
use videosift_core::media::{
    Decoder, FRAME_HEIGHT, FRAME_WIDTH, MediaError, MediaTools, MediaWindow, StagedMedia,
    StreamKind,
};

fn tool(name: &str) -> PathBuf {
    PathBuf::from(std::env::var_os(name).expect("Set an absolute test-tool path"))
}

fn tools() -> MediaTools {
    MediaTools::new(tool("VIDEOSIFT_FFMPEG"), tool("VIDEOSIFT_FFPROBE")).unwrap()
}

fn generate(arguments: &[&str], cwd: &Path, filename: &str) {
    let output = Command::new(tool("VIDEOSIFT_FFMPEG"))
        .current_dir(cwd)
        .args(["-hide_banner", "-nostdin", "-loglevel", "error"])
        .args(arguments)
        .arg(filename)
        .output()
        .expect("start FFmpeg fixture generator");
    assert!(
        output.status.success(),
        "synthetic fixture generation failed"
    );
}

async fn stage(directory: &TempDir, name: &str) -> StagedMedia {
    StagedMedia::open(directory.path(), Path::new(name), directory.path(), None)
        .await
        .unwrap()
}

#[tokio::test]
#[ignore = "requires trusted ffmpeg and ffprobe binaries"]
async fn probes_selects_and_aligns_delayed_pcm() {
    let directory = tempfile::tempdir().unwrap();
    generate(
        &[
            "-f",
            "lavfi",
            "-i",
            "color=black:size=64x64:rate=10:duration=3",
            "-itsoffset",
            "0.5",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=16000:duration=2",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=720:sample_rate=16000:duration=3",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-map",
            "2:a",
            "-c:v",
            "ffv1",
            "-c:a",
            "pcm_s16le",
        ],
        directory.path(),
        "含 空格.mkv",
    );
    let input = stage(&directory, "含 空格.mkv").await;
    let source = std::fs::read(directory.path().join("含 空格.mkv")).unwrap();
    assert_eq!(input.source_id(), blake3::hash(&source));
    let tools = tools();
    let info = tools.probe(&input, None).await.unwrap();
    assert_eq!(info.duration_ms, Some(3000));
    assert!(matches!(
        info.select(StreamKind::Audio, None),
        Err(MediaError::SelectStream)
    ));
    assert!(matches!(
        info.select(StreamKind::Audio, Some(0)),
        Err(MediaError::InvalidStream)
    ));
    let clip = tools
        .extract_pcm(
            &input,
            &info,
            Some(1),
            MediaWindow::new(250, 1000).unwrap(),
            None,
        )
        .await
        .unwrap();
    assert_eq!(clip.duration_ms(), 1000);
    assert_eq!(clip.media_span(250, 900).unwrap(), (500, 1150));
    assert!(matches!(
        clip.media_span(0, 1001),
        Err(MediaError::InvalidWindow)
    ));
    let wav = clip.into_wav();
    assert_eq!(&wav[..4], b"RIFF");
    assert_eq!(&wav[24..28], &16000u32.to_le_bytes());
    assert_eq!(wav.len(), 44 + 32_000);
    assert!(wav[44..44 + 249 * 32].iter().all(|byte| *byte == 0));
    assert!(
        wav[44 + 253 * 32..44 + 350 * 32]
            .iter()
            .any(|byte| *byte != 0)
    );
    let shifted = tools
        .extract_pcm(
            &input,
            &info,
            Some(2),
            MediaWindow::new(1200, 300).unwrap(),
            None,
        )
        .await
        .unwrap();
    assert_eq!(shifted.media_span(10, 300).unwrap(), (1210, 1500));
    let cancelled = tokio::sync::watch::channel(true);
    assert!(matches!(
        tools.probe(&input, Some(cancelled.1)).await,
        Err(MediaError::Cancelled)
    ));
}

#[tokio::test]
#[ignore = "requires trusted ffmpeg and ffprobe binaries"]
async fn retains_local_formula_change_and_skips_unchanged_frames() {
    let directory = tempfile::tempdir().unwrap();
    let mut raw = Vec::new();
    let bytes = FRAME_HEIGHT * FRAME_WIDTH * 3;
    for frame_number in 0..6 {
        let mut frame = vec![255; bytes];
        let mut pixel = |x: usize, y: usize| frame[(y * FRAME_WIDTH + x) * 3..][..3].fill(0);
        for x in 160..176 {
            pixel(x, 86);
            pixel(x, 91);
        }
        if (2..5).contains(&frame_number) {
            for diagonal in 0..12 {
                pixel(161 + diagonal, 95 - diagonal);
            }
        }
        if frame_number == 4 {
            pixel(31, 33);
        }
        raw.extend(frame);
    }
    std::fs::write(directory.path().join("frames.rgb"), raw).unwrap();
    generate(
        &[
            "-f",
            "rawvideo",
            "-pixel_format",
            "rgb24",
            "-video_size",
            "320x180",
            "-framerate",
            "2",
            "-i",
            "frames.rgb",
            "-c:v",
            "ffv1",
        ],
        directory.path(),
        "formula.mkv",
    );
    let input = stage(&directory, "formula.mkv").await;
    let tools = tools();
    let info = tools.probe(&input, None).await.unwrap();
    assert!(matches!(
        info.select(StreamKind::Audio, None),
        Err(MediaError::NoStream)
    ));
    let frames = tools
        .keyframes(
            &input,
            &info,
            None,
            MediaWindow::new(500, 2500).unwrap(),
            None,
        )
        .await
        .unwrap();
    assert_eq!(
        frames.iter().map(|f| f.timestamp_ms).collect::<Vec<_>>(),
        [500, 1000, 2500]
    );
    assert!(frames.iter().all(|f| f.rgb.len() == bytes));
    assert_ne!(frames[0].evidence_id, frames[1].evidence_id);

    let packets = [[1000, 1500], [2500, 3000]];
    let hashes = tools
        .terminal_jpegs(&input, &info, 0, &packets, directory.path())
        .await
        .unwrap();
    let jpeg = std::fs::read(directory.path().join("1000.jpg")).unwrap();
    assert_eq!(&jpeg[..2], &[0xff, 0xd8]);
    assert_ne!(hashes[0], hashes[1]);
    assert_eq!(
        tools
            .terminal_jpegs(&input, &info, 0, &packets, directory.path())
            .await
            .unwrap(),
        hashes
    );
    assert!(
        tools
            .terminal_jpegs(&input, &info, 0, &[[1001, 1500]], directory.path())
            .await
            .is_err()
    );
    std::fs::write(directory.path().join("1000.jpg"), b"substituted").unwrap();
    assert!(
        tools
            .terminal_jpegs(&input, &info, 0, &packets[..1], directory.path())
            .await
            .is_err()
    );
    generate(
        &[
            "-i",
            "formula.mkv",
            "-c",
            "copy",
            "-metadata",
            "title=Second source",
        ],
        directory.path(),
        "remux.mkv",
    );
    let remux = stage(&directory, "remux.mkv").await;
    assert!(
        tools
            .terminal_jpegs(&remux, &info, 0, &packets, directory.path())
            .await
            .is_err()
    );
}

#[tokio::test]
#[ignore = "requires trusted ffmpeg and ffprobe binaries"]
async fn rejects_corrupt_media_and_reference_demuxers() {
    let directory = tempfile::tempdir().unwrap();
    std::fs::write(directory.path().join("broken"), b"not a video").unwrap();
    std::fs::write(
        directory.path().join("playlist"),
        b"ffconcat version 1.0\nfile private.wav\n",
    )
    .unwrap();
    for filename in ["broken", "playlist"] {
        let media = stage(&directory, filename).await;
        assert!(matches!(
            tools().probe(&media, None).await,
            Err(MediaError::ToolFailed)
        ));
    }
}

#[tokio::test]
#[ignore = "requires trusted ffmpeg and ffprobe binaries and optionally a native GPU"]
async fn measures_cpu_and_reports_real_accelerator_availability() {
    let directory = tempfile::tempdir().unwrap();
    generate(
        &[
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=1280x720:rate=30:duration=2",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
        ],
        directory.path(),
        "synthetic-h264.mp4",
    );
    let input = stage(&directory, "synthetic-h264.mp4").await;
    let tools = tools();
    let info = tools.probe(&input, None).await.unwrap();
    let window = MediaWindow::new(0, 2000).unwrap();
    let mut cpu = Vec::new();
    for _ in 0..3 {
        cpu.push(
            tools
                .measure_decode(&input, &info, None, window, Decoder::Cpu, None)
                .await
                .unwrap()
                .as_secs_f64(),
        );
    }
    let advertised = tools.accelerators().await.unwrap();
    println!("CPU wall seconds {cpu:?}. Compiled accelerator list {advertised:?}");
    for (name, decoder) in [("qsv", Decoder::Qsv), ("d3d11va", Decoder::D3d11va)] {
        if advertised.iter().any(|value| value == name) {
            let mut durations = Vec::new();
            for _ in 0..3 {
                match tools
                    .measure_decode(&input, &info, None, window, decoder, None)
                    .await
                {
                    Ok(time) => durations.push(time.as_secs_f64()),
                    Err(error) => {
                        println!("{name} unavailable for H.264 decode: {error}");
                        break;
                    }
                }
            }
            if durations.len() == 3 {
                println!("{name} wall seconds {durations:?}");
            }
        }
    }
}
