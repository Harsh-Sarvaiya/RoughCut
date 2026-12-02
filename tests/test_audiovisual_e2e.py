"""Real edit using two synthetic flite sentences, six seconds of silence and a generated screen."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

import av
from imageio_ffmpeg import get_ffmpeg_exe
from PIL import Image, ImageDraw

from roughcut.observer import LocalObserver
from roughcut.pipeline import ROOT
from roughcut.review import picture_window, sound_window
from roughcut.types import FPS


def ffmpeg(*args):
    subprocess.run([get_ffmpeg_exe(), "-nostdin", "-loglevel", "error", *map(str, args)], check=True)


def make_pair(work: Path):
    """Give two screens the same narration and pause. Change only one screen in the pause."""
    clips = work / "input"
    clips.mkdir()
    for state, color in [("OFFLINE", "#ad383b"), ("HEALTHY", "#168346")]:
        im = Image.new("RGB", (640, 360), "#182331")
        draw = ImageDraw.Draw(im)
        draw.text((48, 36), "Service monitor", font_size=42, fill="white")
        draw.rounded_rectangle((48, 132, 590, 270), radius=14, fill=color)
        draw.text((82, 162), state, font_size=64, fill="white")
        im.save(work / f"{state}.png")
    # This fixed, lossless test recording puts the silent gap at 2.765 to 8.765 seconds.
    narration = Path(__file__).parent / "fixtures" / "status-read.flac"
    reveal = 5.765
    duration = 12.005

    def still(name):
        return ["-loop", "1", "-framerate", str(FPS), "-i", work / name]
    common = ["-t", f"{duration:.5f}", "-c:v", "libx264", "-threads:v", "2", "-pix_fmt", "yuv420p",
              "-c:a", "aac", "-ar", "48000", "-b:a", "96k"]
    ffmpeg(*still("OFFLINE.png"), "-i", narration, "-map", "0:v", "-map", "1:a",
           *common, clips / "1 idle.mp4")
    # Return to OFFLINE before speech resumes. An endpoint-only comparison would miss the event.
    ffmpeg(*still("OFFLINE.png"), *still("HEALTHY.png"), "-i", narration, "-filter_complex_threads", "1",
           "-filter_complex", f"[0:v][1:v]overlay=enable='between(t,{reveal-1:.5f},{reveal+1:.5f})'[v]",
           "-map", "[v]", "-map", "2:a", *common, clips / "2 recovery.mov")
    shutil.copyfile(clips / "1 idle.mp4", clips / "3 identical.mp4")
    return clips, round(reveal * FPS)


@unittest.skipUnless(os.getenv("ROUGHCUT_TEST_MODELS") == "1", "set ROUGHCUT_TEST_MODELS=1 for a real edit")
class RealEdit(unittest.TestCase):
    def test_recovery_survives_same_words_and_silence(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.check_edit(Path(tmp))

    def test_audible_speech_is_protected_with_an_unchanged_picture(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            clips, _ = make_pair(work)
            with av.open(str(clips / "1 idle.mp4")) as movie:
                frames = movie.streams.video[0].frames
            pictures, _, _ = picture_window(clips / "1 idle.mp4", FPS * 4, FPS * 6, frames)
            wav = work / "listening.wav"
            ffmpeg("-i", Path(__file__).parent / "fixtures" / "status-read.flac",
                   "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", wav)
            observer = LocalObserver(work, ROOT / ".models", print)
            try:
                observer.start()
                silence = observer.observe(pictures, sound_window(wav, FPS * 4, FPS * 6), "confirmed silence")
                voice = observer.observe(pictures, sound_window(wav, 0, 82), "confirmed silence")
            finally:
                observer.close()
            self.assertEqual(silence["sound"], "quiet", silence)
            self.assertEqual(silence["sound_basis"], "zero-valued samples")
            self.assertGreater(voice["peak_pcm16"], 260)
            self.assertTrue(voice["observation"].strip())
            self.assertEqual(voice["sound"], "speech_or_sound", voice)

    @unittest.skipUnless(os.name == "nt" or os.getenv("DISPLAY"), "requires a desktop display")
    def test_drop_window_exports_and_opens_the_selected_clip(self):
        import tkinter as tk
        from tkinterdnd2 import DND_FILES
        from roughcut.gui import DropWindow

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            inputs, _ = make_pair(work)
            clip = inputs / "1 idle.mp4"
            original = hashlib.sha256(clip.read_bytes()).hexdigest()
            root = tk.Tk()
            try:
                window = DropWindow(root, work / "output", ROOT / ".models")
                root.update()
                self.assertTrue(window.can_drop)
                target = str(window.drop)
                native_types = root.tk.call("tkdnd::platform_specific_types", (DND_FILES,))
                typ = root.tk.splitlist(native_types)[0]
                event = "::tkdnd::generic::"
                data = root.tk.call("list", str(clip))
                x, y = window.drop.winfo_rootx() + 4, window.drop.winfo_rooty() + 4
                root.tk.call(event + "HandleEnter", target, "test-source", (typ,), (typ,), ("copy",), ())
                root.tk.call(event + "SetDroppedData", data)
                self.assertEqual(root.tk.call(event + "HandlePosition", target, "test-source", (), x, y, "copy"), "copy")
                root.tk.call(event + "SetDroppedData", data)
                self.assertEqual(root.tk.call(event + "HandleDrop", target, "test-source", (), x, y, 0), "copy")
                self.assertEqual(len(window.clips), 1)
                self.assertTrue(window.clips[0].samefile(clip))
                with patch("roughcut.gui.messagebox.showerror") as error:
                    window.action.invoke()
                    limit = time.monotonic() + 240
                    while window.busy and time.monotonic() < limit:
                        root.update()
                        time.sleep(.03)
                    self.assertFalse(window.busy, "GUI export timed out")
                    error.assert_not_called()
                self.assertEqual(window.action.cget("text"), "Open video")
                self.assertTrue(window.video.is_file())
                report = json.loads((window.video.parent / "edit.json").read_text(encoding="utf-8"))
                self.assertTrue(any(c["decision"] == "trim" for c in report["audiovisual_review"]["candidates"]))
                with patch("roughcut.gui.open_video") as play:
                    window.action.invoke()
                    play.assert_called_once_with(window.video)
                self.assertEqual(hashlib.sha256(clip.read_bytes()).hexdigest(), original)
            finally:
                root.destroy()

    def check_edit(self, work):
        clips, marker = make_pair(work)
        def fingerprints():
            return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in clips.iterdir()}
        originals = fingerprints()
        output = work / "output"
        command = (["cmd.exe", "/d", "/c", "edit.cmd"] if os.name == "nt"
                   else [sys.executable, "-m", "roughcut"])
        subprocess.run([*command, "--input", str(clips), "--output", str(output)], cwd=ROOT, check=True)
        folder, = output.iterdir()
        report = json.loads((folder / "edit.json").read_text(encoding="utf-8"))
        candidates = report["audiovisual_review"]["candidates"]
        print("Review decisions:", [(r["source"], r["decision"], r["reason"]) for r in candidates], flush=True)
        self.assertIsNone(report["audiovisual_review"]["unavailable"])
        for i, decision in [(0, "trim"), (1, "keep")]:
            r, = [r for r in candidates if r["source"] == i and r["proposal"] == "confirmed silence"
                  and r["start"] <= marker < r["end"]]
            self.assertEqual(r["decision"], decision, r)
            self.assertTrue(r["windows"][0]["observation"].strip())
        self.assertTrue(any(r["source"] == 2 and r["reason"] == "identical editing copies" for r in candidates))
        frames = report["total_frames"]
        self.assertEqual({c["source"] for c in report["cuts"]}, {0, 1})
        cursor, output_marker = 0, None
        for cut in report["cuts"]:
            if cut["source"] == 1 and cut["start"] <= marker < cut["end"]:
                output_marker = cursor + marker - cut["start"]
            cursor += cut["end"] - cut["start"]
        self.assertIsNotNone(output_marker)
        with av.open(str(folder / "finished.mp4")) as movie:
            video, audio = movie.streams.video[0], movie.streams.audio[0]
            self.assertEqual((video.width, video.height, video.frames, video.codec_context.name),
                             (1920, 1080, frames, "h264"))
            self.assertEqual(audio.codec_context.name, "aac")
            movie.seek(int(output_marker / FPS / video.time_base), stream=video)
            for frame in movie.decode(video):
                if round(frame.pts * frame.time_base * FPS) == output_marker:
                    r, g, b = frame.to_image().getpixel((1500, 600))
                    self.assertGreater(g - r, 65, "the green recovery panel disappeared from the MP4")
                    self.assertGreater(g - b, 35)
                    break
            else:
                self.fail("missing output marker frame")
        xml = ElementTree.parse(folder / "timeline.xml")
        self.assertEqual(int(xml.findtext("sequence/duration")), frames)
        for track in xml.findall(".//sequence/media/*/track"):
            self.assertEqual([(int(c.findtext("in")), int(c.findtext("out"))) for c in track.findall("clipitem")],
                             [(c["start"], c["end"]) for c in report["cuts"]])
        self.assertTrue(all((folder / s["media"]).is_file() for s in report["sources"]))
        self.assertEqual(fingerprints(), originals)
