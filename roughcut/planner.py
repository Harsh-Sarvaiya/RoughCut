"""Return only actual source ranges. Acoustics and timestamps must agree on silence."""
import math

from .types import Cut, FPS, Source


def pause_removals(source: Source) -> list[tuple[int, int, str]]:
    if not source.words:
        return []
    # Retain room tone beside every word. Inside a pause keep 0.30 s at each end.
    gaps = []
    last = 0.0
    for word in source.words:
        if word.start > last:
            gaps.append((last, word.start))
        last = max(last, word.end)
    gaps.append((last, source.seconds))
    result = []
    i = 0
    for lo, hi in source.quiet:
        while i < len(gaps) and gaps[i][1] <= lo:
            i += 1
        j = i
        while j < len(gaps) and gaps[j][0] < hi:
            a, b = max(lo, gaps[j][0]), min(hi, gaps[j][1])
            if b - a >= 1.25:
                start = 0 if a <= 0.001 else math.ceil((a + 0.30) * FPS)
                end = source.frames if b >= source.seconds - 0.001 else math.floor((b - 0.30) * FPS)
                if end > start:
                    result.append((start, end, "confirmed silence"))
            j += 1
    return result


def kept_ranges(index: int, frames: int, removed: list[tuple[int, int, str]]) -> list[Cut]:
    cursor = 0
    cuts = []
    for start, end, reason in sorted(removed):
        if not 0 <= start < end <= frames:
            raise ValueError(f"Invalid {reason} cut {start}..{end} in {frames} frames")
        if start > cursor:
            cuts.append(Cut(index, cursor, start))
        cursor = max(cursor, end)
    if cursor < frames:
        cuts.append(Cut(index, cursor, frames))
    return cuts


def plan(sources, encode=None):
    cuts, decisions = [], []
    for i, source in enumerate(sources):
        removed = pause_removals(source)
        cuts.extend(kept_ranges(i, source.frames, removed))
        for start, end, reason in removed:
            decisions.append(dict(source=i, start=start, end=end, reason=reason))
    return cuts, decisions
