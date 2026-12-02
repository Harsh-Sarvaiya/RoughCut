"""One run publishes one complete edit directory."""
import argparse
import json
import re
import sys
import tempfile
import uuid
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from . import media, models
from .planner import plan
from .timeline import write_timeline
from .types import FPS, Source

ROOT = Path(__file__).resolve().parents[1]


def natural_key(path):
    return ([int(s) if s.isdigit() else s.casefold() for s in re.split(r"([0-9]+)", path.name)], path.name)


def run(input_dir: Path, output_dir: Path, cache: Path) -> Path:
    input_dir, output_dir, cache = (p.resolve() for p in (input_dir, output_dir, cache))
    if not input_dir.is_dir():
        raise ValueError(f"Input folder does not exist: {input_dir}")
    for dest in (output_dir, cache):
        if dest.is_relative_to(input_dir) or input_dir.is_relative_to(dest):
            raise ValueError(f"Keep input and working/output folders separate: {dest}")
    clips = sorted((p for p in input_dir.iterdir()
                    if p.is_file() and p.suffix.lower() in {".mp4", ".mov"}), key=natural_key)
    if not clips:
        raise ValueError(f"Drop at least one MP4 or MOV in {input_dir} and run again.")
    output_dir.mkdir(parents=True, exist_ok=True)
    run_id = f"edit-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}"
    final = output_dir / run_id
    whisper = None
    with tempfile.TemporaryDirectory(prefix=".roughcut-", dir=output_dir) as tmp:
        work = Path(tmp)
        stage = work / "publish"
        masters = stage / "media"
        masters.mkdir(parents=True)
        sources = []
        for i, path in enumerate(clips, 1):
            print(f"[{i}/{len(clips)}] Preparing {path.name}", flush=True)
            master = masters / f"source-{i:04}.mov"
            try:
                frames, has_audio = media.conform(path, master)
                words, quiet, language = [], [], "und"
                if has_audio:
                    wav = work / f"voice-{i}.wav"
                    quiet = media.speech_audio(master, wav, frames / FPS)
                    if whisper is None:
                        whisper = models.load_whisper(cache)
                    print(f"[{i}/{len(clips)}] Transcribing locally", flush=True)
                    words, language = models.transcribe(whisper, wav, frames / FPS)
                    wav.unlink()
                if not words:
                    print("  No timed speech. Keeping this clip in full.", flush=True)
                sources.append(Source(path, master.name, frames, words, quiet, language))
            except Exception as exc:
                raise RuntimeError(f"Could not process {path.name}: {exc}") from exc
        del whisper
        cuts, decisions = plan(sources, lambda texts: models.topic_vectors(cache, texts))
        if not cuts:
            raise RuntimeError("The edit is empty. Review the input clips.")
        total = sum(c.frames for c in cuts)
        print(f"Rendering {len(cuts)} shots, {total / FPS:.1f} seconds...", flush=True)
        media.render(cuts, sources, masters, work, stage / "finished.mp4")
        write_timeline(stage / "timeline.xml", final / "media", sources, cuts)
        report = {
            "fps": FPS, "total_frames": total,
            "sources": [dict(original=s.original.name, media=f"media/{s.media_name}",
                             frames=s.frames, language=s.language, words=[asdict(w) for w in s.words])
                        for s in sources],
            "cuts": [asdict(c) for c in cuts], "decisions": decisions,
        }
        (stage / "edit.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        stage.rename(final)
    return final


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
