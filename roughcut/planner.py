"""Return only actual source ranges. Acoustics and timestamps must agree on silence."""
import math
import re
from statistics import mean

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


def text_key(words):
    return " ".join(w.text.casefold().strip(".,!?;:") for w in words).strip()


def accounted(source):
    """An untranscribed audible stretch vetoes deletion of a whole take."""
    spans = sorted(source.quiet + [(w.start - .30, w.end + .30) for w in source.words])
    cursor = 0.0
    for start, end in spans:
        if start > cursor + .15:
            return False
        cursor = max(cursor, end)
    return cursor >= source.seconds - .15


def role(text):
    if re.match(r"^(welcome (back|to)|in this video|today we will)", text):
        return 0
    if re.match(r"^(thanks for watching|thank you for watching|to sum up|in conclusion)", text):
        return 100
    numbers = "one two three four five six seven eight nine ten".split()
    match = re.match(r"^step (\w+)\b", text)
    if match:
        n = match[1]
        if n in numbers:
            return numbers.index(n) + 2
        if n in [str(i) for i in range(1, 11)]:
            return int(n) + 1
    return 50


def slate_removals(source):
    # A complete production instruction between two measured gaps, with speech after it.
    removed = []
    for (_, left), (right, _) in zip(source.quiet, source.quiet[1:]):
        words = [w for w in source.words if left - .12 <= (w.start + w.end) / 2 <= right + .12]
        if (text_key(words) in {"cut that", "scratch that", "let me start over", "let me try that again"}
                and all(w.probability >= .75 for w in words)
                and any(w.start > right for w in source.words)):
            removed.append((max(0, math.floor(left * FPS)), min(source.frames, math.ceil(right * FPS)), "spoken restart cue"))
    return removed


def plan(sources, encode=None, *, reviewer=None):
    decisions, by_source, seen, roles, english = [], {}, {}, {}, {}
    for i, source in enumerate(sources):
        text = text_key(source.words)
        confident = bool(source.words) and mean(w.probability for w in source.words) >= .80
        english[i] = confident and source.language == "en"
        duplicate = None
        if reviewer is not None and confident and len(text.split()) >= 8 and accounted(source):
            earlier = seen.setdefault(text, [])
            duplicate = next((j for j in earlier if reviewer.same_take(i, j)), None)
            if duplicate is None:
                earlier.append(i)
        if duplicate is not None:
            removed = [(0, source.frames, f"duplicate of {sources[duplicate].original.name}")]
        else:
            proposals = pause_removals(source)
            if english[i]:
                proposals.extend(slate_removals(source))
            removed = [(a, b, reason) for a, b, reason in proposals
                       if reviewer is not None and reviewer.allows(i, a, b, reason)]
        ranges = kept_ranges(i, source.frames, removed)
        if ranges:
            by_source[i] = ranges
            roles[i] = role(text) if english[i] else 50
        decisions.extend(dict(source=i, start=a, end=b, reason=r) for a,b,r in removed)
    order = list(by_source)
    start = 0
    while start < len(order):
        if not english[order[start]]:
            start += 1
            continue
        end = start + 1
        while end < len(order) and english[order[end]]:
            end += 1
        group = order[start:end]
        group.sort(key=lambda i: 0 if roles[i] == 0 else 2 if roles[i] == 100 else 1)
        steps = iter(sorted([i for i in group if 1 < roles[i] < 50], key=roles.get))
        group = [next(steps) if 1 < roles[i] < 50 else i for i in group]
        if encode and len(group) >= 3 and sum(roles[i] == 50 for i in group) >= 2:
            texts = [text_key(part) for i in group for part in (sources[i].words[:35], sources[i].words[-35:])]
            vec = encode(texts)
            positions = {i:k*2 for k,i in enumerate(group)}
            for k in range(1,len(group)-1):
                a,b = group[k:k+2]
                if roles[a] == roles[b] == 50:
                    tail = vec[positions[group[k-1]]+1]
                    current, alternate = tail @ vec[positions[a]], tail @ vec[positions[b]]
                    if alternate >= .58 and alternate > current + .20:
                        group[k:k+2] = [b,a]
        if group != order[start:end]:
            decisions.append(dict(reason="transcript-guided order", before=order[start:end], after=group))
        order[start:end] = group
        start = end
    return [cut for i in order for cut in by_source[i]], decisions
