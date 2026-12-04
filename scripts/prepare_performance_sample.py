"""Generate the fixed four-board clip and recognition input from an authorized WAV."""

import argparse
import subprocess
import tempfile
from pathlib import Path


def main():
    import cv2
    import numpy as np

    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("ffmpeg", "audio", "output"):
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        for i in range(4):
            frame = np.full((180, 320, 3), 255, np.uint8)
            cv2.putText(
                frame,
                f"RATE {42 + i}",
                (16, 90),
                cv2.FONT_HERSHEY_SIMPLEX,
                1.2,
                (0, 0, 0),
                2,
                cv2.LINE_AA,
            )
            if not cv2.imwrite(str(Path(tmp) / f"{i}.ppm"), frame):
                raise OSError("Could not write synthetic frame")
            if i == 0:
                # One explicitly labelled line, cropped from the first board.
                crop = frame[48:96, 10:198]
                tensor = np.zeros((1, 3, 48, 320), np.float32)
                tensor[0, :, :, : crop.shape[1]] = crop.transpose(2, 0, 1) / 127.5 - 1
                np.save(args.output / "line.npy", tensor)
        subprocess.run(
            [
                args.ffmpeg,
                "-nostdin",
                "-v",
                "error",
                "-framerate",
                "1",
                "-i",
                str(Path(tmp) / "%d.ppm"),
                "-i",
                args.audio,
                "-r",
                "4",
                "-c:v",
                "libx264",
                "-threads",
                "1",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "pcm_s16le",
                "-map_metadata",
                "-1",
                "-fflags",
                "+bitexact",
                args.output / "boards.mkv",
            ],
            check=True,
        )


if __name__ == "__main__":
    main()
