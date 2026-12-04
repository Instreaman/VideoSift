"""Entry point for a supervised local source-image observation job."""

import json
import sys
from pathlib import Path

# Isolated Python (-I) ignores the application path. Load only the installed sibling package.
sys.path.insert(0, str(Path(__file__).resolve().parent))


def main():
    from reader_visual.job import generate

    try:
        if len(sys.argv) != 2:
            raise ValueError("Expected one private task directory")
        result = generate(Path(sys.argv[1]))
    except (OSError, KeyError, TypeError, ValueError):
        print("Invalid source pixels or frozen formula observations", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
