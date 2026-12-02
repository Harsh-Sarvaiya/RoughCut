"""Check a proposed removal against time-aligned picture and sound."""
import http.client
import io
import wave
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
from PIL import Image

from .models import digest
from .observer import LocalObserver
from .types import FPS, Source

WINDOW = 6 * FPS
# Mean RGB change in a local 4x4 patch of a 128x72 thumbnail (0..255).
CHANGE_LIMIT = 38


def change_score(a: np.ndarray, b: np.ndarray) -> float:
    diff = np.abs(a - b).reshape(18, 4, 32, 4, 3)
    return float(diff.mean(axis=(1, 3, 4)).max())


def picture_window(path: Path, start: int, end: int, frames: int):
    """Check every decoded frame, including a short margin across window boundaries."""
    first = max(0, start - FPS // 3)
    stop = min(frames, end + FPS // 3)
    indices = [start + (end - start - 1) * i // 3 for i in range(4)]
    panels, best_change = {}, 0.0
    peak, peak_index, peak_score = None, None, 0.0
    previous = anchor = None
    expected = first
    with av.open(str(path)) as movie:
        stream = movie.streams.video[0]
        movie.seek(int(Fraction(first, FPS) / stream.time_base), stream=stream)
        for frame in movie.decode(stream):
            if frame.pts is None:
                raise ValueError("Picture has no timestamp.")
            index = round(frame.pts * frame.time_base * FPS)
            if index < first:
                continue
            if index != expected:
                raise ValueError("Missing picture at a review boundary.")
            if index in indices:
                panels[index] = frame.reformat(width=400, height=225, format="rgb24").to_image()
            tiny = frame.reformat(width=128, height=72, format="rgb24").to_ndarray().astype(np.int16)
            if previous is not None:
                from_first = change_score(anchor, tiny)
                best_change = max(best_change, change_score(previous, tiny), from_first)
                if start < index < end - 1 and from_first >= CHANGE_LIMIT and from_first > peak_score:
                    peak, peak_index, peak_score = frame, index, from_first
            else:
                anchor = tiny
            previous = tiny
            expected += 1
            if expected == stop:
                break
    if expected != stop:
        raise ValueError("Could not read the complete picture interval.")
    if peak is not None and peak_index not in indices:
        # Give even a one-frame reveal a place in the four pictures sent to the model.
        slot = min((1, 2), key=lambda i: abs(indices[i] - peak_index))
        indices[slot] = peak_index
        indices.sort()
        panels[peak_index] = peak.reformat(width=400, height=225, format="rgb24").to_image()
    sheet = Image.new("RGB", (800, 450))
    for i, index in enumerate(indices):
        sheet.paste(panels[index], ((i % 2) * 400, (i // 2) * 225))
    output = io.BytesIO()
    sheet.save(output, format="JPEG", quality=90)
    return output.getvalue(), indices, best_change


def sound_window(path: Path, start: int, end: int) -> bytes:
    with wave.open(str(path), "rb") as src:
        rate = src.getframerate()
        if (rate, src.getnchannels(), src.getsampwidth()) != (16_000, 1, 2):
            raise ValueError("Unexpected format for the review audio.")
        first = start * rate // FPS
        count = end * rate // FPS - first
        src.setpos(first)
        data = src.readframes(count)
    if len(data) != count * 2:
        raise ValueError("Could not read the complete sound interval.")
    out = io.BytesIO()
    with wave.open(out, "wb") as dest:
        dest.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        dest.writeframes(data)
    return out.getvalue()


class CutReviewer:
    def __init__(self, sources: list[Source], masters: Path, work: Path, cache: Path, progress):
        self.sources, self.masters, self.work = sources, masters, work
        self.progress = progress
        self.observer = LocalObserver(work, cache, progress)
        self.ready = False
        self.unavailable = None
        self.records = []
        self.hashes = {}

    def same_take(self, index: int, other: int) -> bool:
        """Require the same full picture and sound before discarding a matching script."""
        paths = [self.masters / self.sources[i].media_name for i in (index, other)]
        identical = False
        try:
            if paths[0].stat().st_size == paths[1].stat().st_size:
                for path in paths:
                    if path not in self.hashes:
                        self.hashes[path] = digest(path)
                identical = self.hashes[paths[0]] == self.hashes[paths[1]]
        except OSError:
            pass
        self.records.append(dict(source=index, start=0, end=self.sources[index].frames, other=other,
                                 proposal="matching transcript", decision="trim" if identical else "keep",
                                 reason="identical editing copies" if identical else "could not confirm identical footage"))
        return identical

    def allows(self, index: int, start: int, end: int, proposal: str) -> bool:
        source = self.sources[index]
        windows = []
        record = dict(source=index, start=start, end=end, proposal=proposal, decision="keep", windows=windows)
        self.records.append(record)
        if not self.ready and self.unavailable is None:
            self.progress("Loading the local picture and sound reviewer (downloads on first use)...")
            try:
                self.observer.start()
                self.ready = True
            except Exception as exc:
                self.observer.close()
                self.unavailable = str(exc)
                self.progress(f"Keeping proposed cuts because review is unavailable: {exc}")
        if self.unavailable is not None:
            record["reason"] = self.unavailable
            return False
        for lo in range(start, end, WINDOW):
            hi = min(lo + WINDOW, end)
            window = dict(start=lo, end=hi)
            windows.append(window)
            self.progress(f"Checking picture and sound in {source.original.name} at {lo / FPS:.1f}s...")
            try:
                jpeg, indices, change = picture_window(self.masters / source.media_name, lo, hi, source.frames)
                wav = sound_window(self.work / f"voice-{index+1}.wav", lo, hi)
                window.update(sample_frames=indices, max_picture_change=round(change, 2))
                try:
                    observed = self.observer.observe(jpeg, wav, proposal)
                except (OSError, RuntimeError, http.client.HTTPException) as exc:
                    self.unavailable = str(exc)
                    self.observer.close()
                    raise
                window.update(observed)
                if change >= CHANGE_LIMIT:
                    record["reason"] = "visible change between frames"
                    return False
                expected_sound = "restart_only" if proposal == "spoken restart cue" else "quiet"
                if observed["sound"] != expected_sound:
                    record["reason"] = "sound needs to stay or was unclear"
                    return False
                if observed["classification"] != "trim":
                    record["reason"] = "model protected this interval"
                    return False
            except Exception as exc:
                record["incomplete"] = True
                record["reason"] = f"Incomplete review: {exc}"
                self.progress(f"Keeping interval at {lo / FPS:.1f}s: {exc}")
                return False
        record.update(decision="trim", reason="all windows passed picture and sound review")
        return True
