"""FFmpeg makes the full-length editing masters and renders the final cut."""
import json
import math
import re
import subprocess
from fractions import Fraction
from pathlib import Path

import av
from imageio_ffmpeg import get_ffmpeg_exe

from .types import Cut, FPS, SAMPLE_RATE, SILENCE_DBFS, Source


def ffmpeg(args: list[str], *, info: bool = False) -> str:
    command = [get_ffmpeg_exe(), "-hide_banner", "-nostdin", "-nostats", "-n",
               "-loglevel", "info" if info else "error", *map(str, args)]
    result = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                            encoding="utf-8", errors="replace",
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise RuntimeError(f"FFmpeg failed ({result.returncode}):\n{result.stderr[-2000:]}")
    return result.stderr


def source_info(path: Path) -> tuple[int, bool]:
    with av.open(str(path)) as movie:
        videos = [s for s in movie.streams.video if not s.disposition.attached_pic & s.disposition]
        if not videos:
            raise ValueError(f"No picture track in {path.name}")
        audio = list(movie.streams.audio[:1])
        # MP4 edit lists can offset audio relative to picture. Preserve the longer track.
        origin = Fraction(movie.start_time or 0, av.time_base)
        ends = [((s.start_time or 0) + s.duration) * s.time_base - origin
                for s in [videos[0], *audio] if s.duration is not None and s.time_base]
        if not ends and movie.duration:
            ends.append(Fraction(movie.duration, av.time_base))
        if not ends or max(ends) <= 0:
            raise ValueError(f"Cannot read a positive duration from {path.name}")
        return math.ceil(max(ends) * FPS), bool(audio)


def loudness_filter(path: Path) -> str:
    target = "loudnorm=I=-16:LRA=11:TP=-1.5"
    log = ffmpeg(["-i", path, "-map", "0:a:0", "-af",
                  "aformat=channel_layouts=stereo," + target + ":print_format=json",
                  "-f", "null", "-"], info=True)
    match = re.search(r'\{\s*"input_i".*?\}', log, flags=re.DOTALL)
    if not match:
        raise RuntimeError(f"Could not measure loudness in {path.name}")
    measured = json.loads(match.group())
    mapping = [("measured_I", "input_i"), ("measured_TP", "input_tp"),
               ("measured_LRA", "input_lra"), ("measured_thresh", "input_thresh"),
               ("offset", "target_offset")]
    if any(not math.isfinite(float(measured[k])) for _, k in mapping):
        # Silence or a very short clip may have no integrated loudness.
        return "anull"
    return target + ":linear=true:" + ":".join(f"{arg}={measured[k]}" for arg, k in mapping)


def conform(original: Path, master: Path) -> tuple[int, bool]:
    frames, has_audio = source_info(original)
    inputs = ["-i", original]
    if has_audio:
        audio = "0:a:0"
        level = loudness_filter(original)
    else:
        inputs += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        audio, level = "1:a:0", "anull"
    picture = (
        "fps=30:start_time=0,"
        "scale=w='max(2,trunc(min(1920,1080*dar)/2)*2)':"
        "h='max(2,trunc(min(1080,1920/dar)/2)*2)',"
        "setsar=1,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,format=yuv420p,"
        "tpad=stop_mode=clone:stop=-1"
    )
    # Pad delayed audio at the head and the shorter stream at the tail.
    sound = f"aresample=48000:async=1:first_pts=0,aformat=channel_layouts=stereo,{level},aresample=48000,apad"
    ffmpeg([*inputs, "-map", "0:V:0", "-map", audio, "-map_metadata", "-1",
            "-map_chapters", "-1", "-vf", picture, "-af", sound, "-t", f"{frames / FPS:.9f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-threads:v", "4",
            "-c:a", "pcm_s16le", "-ar", str(SAMPLE_RATE), "-ac", "2", master])
    with av.open(str(master)) as movie:
        actual = movie.streams.video[0].frames
    if actual != frames:
        raise RuntimeError(f"Expected {frames} frames in {master.name}, found {actual}")
    return frames, has_audio


def speech_audio(master: Path, wav: Path, seconds: float) -> list[tuple[float, float]]:
    # Test both stereo channels before downmixing. Opposite phase must not count as silence.
    log = ffmpeg(["-i", master, "-map", "0:a:0", "-af", f"silencedetect=n={SILENCE_DBFS}dB:d=0.12",
                  "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", wav], info=True)
    quiet = []
    start = None
    for kind, value in re.findall(r"silence_(start|end):\s*([-+0-9.eE]+)", log):
        t = max(0.0, min(seconds, float(value)))
        if kind == "start":
            start = t
        elif start is not None:
            quiet.append((start, t))
            start = None
    if start is not None:
        quiet.append((start, seconds))
    return quiet


def render(cuts: list[Cut], sources: list[Source], media: Path, work: Path, output: Path):
    # Bounded memory and command length even with hundreds of cuts. PCM parts avoid
    # accumulating AAC encoder delay. Encode the continuous final audio only once.
    manifest = work / "parts.ffconcat"
    with manifest.open("w", encoding="ascii", newline="\n") as listing:
        listing.write("ffconcat version 1.0\n")
        for index, cut in enumerate(cuts):
            source = media / sources[cut.source].media_name
            part = work / f"part-{index:06d}.mov"
            length = cut.frames / FPS
            samples = cut.frames * (SAMPLE_RATE // FPS)
            sound = (f"atrim=end_sample={samples},apad=whole_len={samples},"
                     f"afade=t=in:ns=192,afade=t=out:ss={samples-192}:ns=192")
            ffmpeg(["-ss", f"{cut.start / FPS:.9f}", "-i", source, "-map", "0:v:0",
                    "-map", "0:a:0", "-t", f"{length:.9f}", "-af", sound,
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-threads:v", "4",
                    "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", part])
            # Only our generated ASCII basenames go in the concat file.
            listing.write(f"file {part.name}\nduration {length:.9f}\n")
    ffmpeg(["-f", "concat", "-safe", "1", "-i", manifest, "-map", "0:v:0", "-map", "0:a:0",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", str(SAMPLE_RATE),
            "-video_track_timescale", "30000", "-movflags", "+faststart", output])
    verify_render(output, sum(c.frames for c in cuts))


def verify_render(path: Path, expected: int) -> None:
    with av.open(str(path)) as movie:
        video, audio = movie.streams.video[0], movie.streams.audio[0]
        if (video.frames, video.width, video.height, video.codec_context.name) != (expected, 1920, 1080, "h264"):
            raise RuntimeError("Rendered video does not match the planned frame count or format")
        if audio.duration is None or abs(float(audio.duration * audio.time_base) - expected / FPS) > 1 / FPS:
            raise RuntimeError("Rendered audio duration does not match the edit")
