"""One run publishes one complete edit directory."""
import json
import re
import tempfile
import uuid
from collections.abc import Callable, Iterable
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from .planner import plan
from .timeline import write_timeline
from .types import FPS, Source

ROOT = Path(__file__).resolve().parents[1]


VIDEO_TYPES = {".mp4", ".mov"}


def natural_key(path: Path):
    return ([int(s) if s.isdigit() else s.casefold() for s in re.split(r"([0-9]+)", path.name)], path.name, str(path))


def run(input_dir: Path, output_dir: Path, cache: Path) -> Path:
    input_dir, output_dir, cache = (p.resolve() for p in (input_dir, output_dir, cache))
    if not input_dir.is_dir():
        raise ValueError(f"Input folder does not exist: {input_dir}")
    for dest in (output_dir, cache):
        if dest.is_relative_to(input_dir) or input_dir.is_relative_to(dest):
            raise ValueError(f"Keep input and working/output folders separate: {dest}")
    clips = [p for p in input_dir.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_TYPES]
    if not clips:
        raise ValueError(f"Drop at least one MP4 or MOV in {input_dir} and run again.")
    return edit_clips(clips, output_dir, cache)


def announce(message: str) -> None:
    print(message, flush=True)


def edit_clips(paths: Iterable[Path], output_dir: Path, cache: Path,
               progress: Callable[[str], None] = announce,
               warning: Callable[[str], None] = announce) -> Path:
    """Process the selected files in place as read-only inputs. Return the published edit folder."""
    from . import media, models
    from .observer import BUILD, MODEL
    from .review import CHANGE_LIMIT, CutReviewer

    output_dir, cache = output_dir.resolve(), cache.resolve()
    clips = sorted(dict.fromkeys(Path(p).resolve() for p in paths), key=natural_key)
    if not clips:
        raise ValueError("Choose at least one MP4 or MOV file.")
    for clip in clips:
        if clip.suffix.lower() not in VIDEO_TYPES or not clip.is_file():
            raise ValueError(f"Cannot open this MP4 or MOV file: {clip}")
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
            progress(f"Preparing clip {i} of {len(clips)}: {path.name}")
            master = masters / f"source-{i:04}.mov"
            try:
                frames, has_audio = media.conform(path, master)
                words, quiet, language = [], [], "und"
                if has_audio:
                    wav = work / f"voice-{i}.wav"
                    quiet = media.speech_audio(master, wav, frames / FPS)
                    if whisper is None:
                        progress("Loading Whisper (downloads on first use)...")
                        whisper = models.load_whisper(cache)
                    progress(f"Transcribing clip {i} of {len(clips)}: {path.name}")
                    words, language = models.transcribe(whisper, wav, frames / FPS)
                if not words:
                    progress(f"Keeping {path.name} in full (no timed speech).")
                sources.append(Source(path, master.name, frames, words, quiet, language))
            except Exception as exc:
                raise RuntimeError(f"Could not process {path.name}: {exc}") from exc
        del whisper
        progress("Choosing takes and arranging clips...")
        reviewer = CutReviewer(sources, masters, work, cache, progress)
        try:
            cuts, decisions = plan(sources, lambda texts: models.topic_vectors(cache, texts), reviewer=reviewer)
        finally:
            reviewer.observer.close()
        if not cuts:
            raise RuntimeError("The edit is empty. Review the input clips.")
        total = sum(c.frames for c in cuts)
        progress(f"Exporting the video ({total / FPS:.0f} seconds)...")
        media.render(cuts, sources, masters, work, stage / "finished.mp4")
        write_timeline(stage / "timeline.xml", final / "media", sources, cuts)
        report = {
            "fps": FPS, "total_frames": total,
            "sources": [dict(original=s.original.name, original_path=str(s.original), media=f"media/{s.media_name}",
                             frames=s.frames, language=s.language, words=[asdict(w) for w in s.words])
                        for s in sources],
            "cuts": [asdict(c) for c in cuts], "decisions": decisions,
            "audiovisual_review": {"model": MODEL, "llama_cpp": BUILD, "change_limit": CHANGE_LIMIT,
                                   "unavailable": reviewer.unavailable, "candidates": reviewer.records},
        }
        (stage / "edit.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        stage.rename(final)
    if reviewer.unavailable or any(r.get("incomplete") for r in reviewer.records):
        warning("Picture and sound review could not finish for some cuts. Those sections were kept. See edit.json.")
    return final
