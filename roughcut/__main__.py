"""Folder-based command-line entry point."""
import argparse
import sys
from pathlib import Path

from .pipeline import ROOT, run


def main(argv=None):
    parser = argparse.ArgumentParser(description="Turn local talking-head clips into a 1080p rough cut.")
    parser.add_argument("--input", type=Path, default=ROOT / "input", help="folder of MP4/MOV files")
    parser.add_argument("--output", type=Path, default=ROOT / "output", help="parent folder for completed edits")
    args = parser.parse_args(argv)
    try:
        dest = run(args.input, args.output, ROOT / ".models")
    except KeyboardInterrupt:
        print("Edit cancelled.", file=sys.stderr)
        return 130
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Edit failed: {exc}", file=sys.stderr)
        return 1
    print(f"Finished video: {dest / 'finished.mp4'}\nEditable timeline: {dest / 'timeline.xml'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
