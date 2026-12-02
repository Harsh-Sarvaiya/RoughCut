"""All edit ranges use a 30 fps clock: start is inclusive, end is exclusive."""
from dataclasses import dataclass
from pathlib import Path

FPS = 30
SAMPLE_RATE = 48_000
SILENCE_DBFS = -42


@dataclass(frozen=True)
class Word:
    text: str
    start: float
    end: float
    probability: float


@dataclass
class Source:
    original: Path
    media_name: str
    frames: int
    words: list[Word]
    quiet: list[tuple[float, float]]
    language: str = "en"

    @property
    def seconds(self) -> float:
        return self.frames / FPS


@dataclass(frozen=True)
class Cut:
    source: int
    start: int
    end: int

    @property
    def frames(self) -> int:
        return self.end - self.start
