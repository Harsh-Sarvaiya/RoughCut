import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave

import av
import numpy as np
from PIL import Image

from roughcut.observer import LocalObserver
from roughcut.planner import plan
from roughcut.review import CHANGE_LIMIT, CutReviewer, WINDOW, picture_window, sound_window
from roughcut.types import Cut, FPS, Source, Word


class MediaWindows(unittest.TestCase):
    def test_one_frame_reveal_is_protected_and_sampled(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "demo.mp4"
            with av.open(str(path), "w") as output:
                stream = output.add_stream("mpeg4", rate=FPS)
                stream.width, stream.height, stream.pix_fmt = 256, 144, "yuv420p"
                for index in range(60):
                    pixels = np.zeros((144, 256, 3), dtype="uint8")
                    if index == 29:
                        pixels[40:64, 68:92] = [20, 220, 80]
                    for packet in stream.encode(av.VideoFrame.from_ndarray(pixels, format="rgb24")):
                        output.mux(packet)
                for packet in stream.encode():
                    output.mux(packet)
            jpeg, indices, score = picture_window(path, 5, 54, 60)
            self.assertIn(29, indices)
            self.assertEqual(sorted(indices), indices)
            self.assertGreaterEqual(score, CHANGE_LIMIT)
            self.assertEqual(Image.open(io.BytesIO(jpeg)).size, (800, 450))
            self.assertLess(picture_window(path, 42, 54, 60)[2], CHANGE_LIMIT)

    def test_wav_samples_join_exactly_at_frame_boundaries(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "voice.wav"
            samples = np.arange(16_000, dtype="<i2").tobytes()
            with wave.open(str(path), "wb") as f:
                f.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                f.writeframes(samples)
            recorded = bytearray()
            for lo, hi in [(0, 7), (7, 16), (16, 30)]:
                with wave.open(io.BytesIO(sound_window(path, lo, hi))) as part:
                    recorded.extend(part.readframes(part.getnframes()))
            self.assertEqual(bytes(recorded), samples)
            with self.assertRaises(ValueError):
                sound_window(path, 20, 45)


class ConservativeReview(unittest.TestCase):
    def setUp(self):
        root = Path(".")
        self.source = Source(root / "talk.mp4", "master.mov", WINDOW * 2, [], [])
        self.review = CutReviewer([self.source], root, root, root, lambda msg: None)
        self.review.observer = Mock()
        self.review.observer.observe.return_value = self.answer()

    @staticmethod
    def answer(sound="quiet", classification="trim"):
        return dict(sound=sound, classification=classification, observation="The screen is still.")

    @patch("roughcut.review.sound_window", return_value=b"wav")
    @patch("roughcut.review.picture_window", return_value=(b"jpeg", [3, 4, 5, 6], 1.0))
    def test_every_window_must_agree(self, picture, sound):
        self.review.observer.observe.side_effect = [self.answer(), self.answer("speech_or_sound")]
        self.assertFalse(self.review.allows(0, 0, WINDOW + 3, "confirmed silence"))
        self.assertEqual(self.review.observer.observe.call_count, 2)
        self.assertEqual(self.review.records[0]["decision"], "keep")

    @patch("roughcut.review.sound_window", return_value=b"wav")
    @patch("roughcut.review.picture_window", return_value=(b"jpeg", [3, 4, 5, 6], 1.0))
    def test_restart_requires_a_heard_restart(self, picture, sound):
        self.assertFalse(self.review.allows(0, 2, 30, "spoken restart cue"))
        self.review.observer.observe.return_value = self.answer("restart_only")
        self.assertTrue(self.review.allows(0, 2, 30, "spoken restart cue"))
        self.review.observer.observe.return_value = self.answer("quiet", "uncertain")
        self.assertFalse(self.review.allows(0, 2, 30, "confirmed silence"))

    @patch("roughcut.review.sound_window", return_value=b"wav")
    @patch("roughcut.review.picture_window", return_value=(b"jpeg", [0, 3, 6, 9], 67.0))
    def test_visible_change_overrules_a_model_trim(self, picture, sound):
        self.assertFalse(self.review.allows(0, 0, 10, "confirmed silence"))
        self.assertEqual(self.review.records[0]["reason"], "visible change between frames")

    @patch("roughcut.review.sound_window", return_value=b"wav")
    @patch("roughcut.review.picture_window", return_value=(b"jpeg", [0, 3, 6, 9], 0))
    def test_timeout_keeps_later_candidates_without_repeating_a_failed_request(self, picture, sound):
        self.review.observer.observe.side_effect = TimeoutError("no reply")
        for start in (0, WINDOW):
            self.assertFalse(self.review.allows(0, start, start + 10, "confirmed silence"))
        self.review.observer.observe.assert_called_once()

    def test_missing_model_and_missing_transcript_keep_the_footage(self):
        self.review.observer.start.side_effect = OSError("offline")
        self.source.words = [Word("Hello", .1, .5, .99), Word("again.", 11.3, 11.7, .99)]
        self.source.quiet = [(.6, 11.2)]
        unvoiced = Source(Path("silent.mov"), "silent.mov", 90, [], [(0., 3.)])
        cuts, _ = plan([self.source, unvoiced], reviewer=self.review)
        self.assertEqual(cuts, [Cut(0, 0, self.source.frames), Cut(1, 0, 90)])
        self.assertEqual(self.review.unavailable, "offline")
        self.review.observer.start.assert_called_once()


class ModelReplies(unittest.TestCase):
    def test_a_clear_signal_overrules_a_quiet_model_vote(self):
        observer = LocalObserver(Path("."), Path("."), print)
        observer.process = Mock()
        observer.process.poll.return_value = None
        wav = io.BytesIO()
        with wave.open(wav, "wb") as recording:
            recording.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            recording.writeframes(np.array([0, -32768, 45, 0], dtype="<i2").tobytes())
        answer = json.dumps(dict(sound="quiet", classification="trim", observation="Still view."))
        reply = {"choices": [{"finish_reason": "stop", "message": {"content": answer}}]}
        with patch.object(observer, "_request", return_value=reply):
            result = observer.observe(b"jpeg", wav.getvalue(), "confirmed silence")
        self.assertEqual(result["model_sound"], "quiet")
        self.assertEqual(result["sound"], "speech_or_sound")
        self.assertEqual(result["peak_pcm16"], 32768)

    def test_partial_or_unrecognized_responses_cannot_authorize_a_cut(self):
        observer = LocalObserver(Path("."), Path("."), print)
        observer.process = Mock()
        observer.process.poll.return_value = None
        wav = io.BytesIO()
        with wave.open(wav, "wb") as sound:
            sound.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            sound.writeframes(bytes(3200))
        for finish, content in [("length", "{}"), ("stop", "{}"), ("stop", "no"),
                                ("stop", json.dumps(dict(sound="unknown", observation="ok", classification="trim")))]:
            with self.subTest(finish=finish, content=content):
                reply = {"choices": [{"finish_reason": finish, "message": {"content": content}}]}
                with patch.object(observer, "_request", return_value=reply), self.assertRaises(ValueError):
                    observer.observe(b"", wav.getvalue(), "confirmed silence")
