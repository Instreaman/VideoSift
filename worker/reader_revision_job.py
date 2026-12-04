"""Compose a reader from the source observations supplied by the Rust task."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def read_slot(path, limit):
    with path.open("rb") as source:
        data = source.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Oversized source observation")
    return json.loads(data)


def main():
    from reader_revision.compose import compose
    from reader_revision.labels import MissingLabels
    from reader_revision.numeric_terminal import RequestFrames
    from reader_revision.scenes import MissingClips, MissingFrames

    try:
        if len(sys.argv) != 2:
            raise ValueError("Expected one private task directory")
        root = Path(sys.argv[1])
        result = compose(
            read_slot(root / "speech.json", 24 * 1024 * 1024),
            read_slot(root / "visual.json", 2 * 1024 * 1024),
            root / "terminal",
        )
        data = json.dumps(
            result, allow_nan=False, ensure_ascii=False, separators=(",", ":")
        ).encode()
        if len(data) > 1024 * 1024:
            raise ValueError("Oversized reader revision")
    except MissingLabels as need:
        data = json.dumps({"label_requests": need.times}, separators=(",", ":")).encode()
    except (MissingFrames, MissingClips, RequestFrames) as need:
        field = "continuous_requests" if isinstance(need, MissingClips) else "terminal_requests"
        data = json.dumps({field: need.spans}, separators=(",", ":")).encode()
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError):
        print("Invalid source observations or reader evidence", file=sys.stderr)
        return 1
    sys.stdout.buffer.write(data + b"\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
