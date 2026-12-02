"""Run one private, CPU-only image and audio model during an edit."""
import base64
import http.client
import io
import json
import os
from pathlib import Path
import platform
import secrets
import socket
import subprocess
import tarfile
import time
import wave
import zipfile

import numpy as np

from .models import model_dir, verified_asset
from .types import SILENCE_DBFS

MODEL = "Gemma 4 E2B it Q4_0"
BUILD = "b11000"
PACKAGES = {
    "Windows": ("win-cpu-x64.zip", "b6f6896d2e98c8af9ec89b2e05db05f469f295019a62446aa7472ce2b52abb29"),
    "Linux": ("ubuntu-x64.tar.gz", "b11fb94cb1f42dfd1db0833427f194185e590e5b93b586d43ef8abbb0c74e861"),
}
SOUNDS = ["quiet", "speech_or_sound", "restart_only", "uncertain"]
SCHEMA = {
    "type": "object",
    "properties": {"sound": {"type": "string", "enum": SOUNDS},
                   "classification": {"type": "string", "enum": ["keep", "trim", "uncertain"]},
                   "observation": {"type": "string"}},
    "required": ["sound", "classification", "observation"], "additionalProperties": False,
}
SOUND_PROMPT = (
    "Listen first. Mark any words or distinct sounds as speech_or_sound, a filming request to "
    "start over as restart_only, and silence or room tone as quiet. Printed words are only visual evidence. "
)
PAUSE_PROMPT = SOUND_PROMPT + (
    "You are reviewing a possible cut for a video editor. The four pictures show this interval "
    "in time order, from top left to bottom right. The audio is from the same interval. "
    "If the display changes, a demonstration unfolds, there is meaningful speech or sound, "
    "or you are unsure, keep it. Keep time to read an instruction or diagram. If it is an uneventful "
    "silent wait on the same view, it is safe "
    "to trim. Answer with a classification and one short factual observation comparing the "
    "earliest and latest views in under 15 words."
)
RESTART_PROMPT = SOUND_PROMPT + (
    "These four panels show one take in time order. Listen to the accompanying recording. "
    "Trim only if the sound is clearly just a filming instruction to start over and the "
    "pictures show nothing important. Keep a gesture, a demonstration, a change on the display, "
    "other speech, or an unclear interval. Give a classification and one short factual observation."
)


def runtime_binary(work: Path, cache: Path, progress) -> Path:
    system = platform.system()
    if system not in PACKAGES or platform.machine().lower() not in {"amd64", "x86_64"}:
        raise RuntimeError("Local picture and sound review requires 64-bit x86 Windows or Linux.")
    suffix, checksum = PACKAGES[system]
    name = f"llama-{BUILD}-bin-{suffix}"
    url = f"https://github.com/ggml-org/llama.cpp/releases/download/{BUILD}/{name}"
    archive = verified_asset(cache / "runtime" / name, url, checksum, progress)
    dest = work / "runtime"
    if system == "Windows":
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(dest)
        return dest / "llama-server.exe"
    with tarfile.open(archive) as bundle:
        bundle.extractall(dest, filter="data")
    return dest / f"llama-{BUILD}" / "llama-server"


class LocalObserver:
    def __init__(self, work: Path, cache: Path, progress):
        self.work, self.cache, self.progress = work, cache, progress
        self.process = None
        self.key = secrets.token_hex(24)
        self.alias = "roughcut-" + secrets.token_hex(8)
        self.port = 0

    def _request(self, path, body=None, timeout=120):
        # An explicit loopback socket also avoids system proxies and HTTP redirects.
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            conn.request("GET" if body is None else "POST", path,
                         body=None if body is None else json.dumps(body).encode(),
                         headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"})
            response = conn.getresponse()
            if response.status != 200:
                raise RuntimeError(f"Local reviewer returned HTTP {response.status}.")
            return json.loads(response.read(64 * 1024))
        finally:
            conn.close()

    def start(self):
        binary = runtime_binary(self.work, self.cache, self.progress)
        weights = model_dir(self.cache, "reviewer", self.progress)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        args = [str(binary), "-m", str(weights / "gemma-4-E2B-it-Q4_0.gguf"),
                "--mmproj", str(weights / "mmproj-gemma-4-E2B-it-Q8_0.gguf"),
                "--host", "127.0.0.1", "--port", str(self.port), "--api-key", self.key,
                "--alias", self.alias, "--offline", "--no-webui", "--no-warmup",
                "--reasoning", "off", "--reasoning-budget", "0", "-ngl", "0", "--no-mmproj-offload", "-np", "1",
                "-c", "3072", "--image-max-tokens", "280", "-t", str(min(5, os.cpu_count() or 1))]
        self.process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(f"Local reviewer exited during startup (code {self.process.returncode}).")
            try:
                if self._request("/health", timeout=2).get("status") == "ok":
                    models = self._request("/v1/models", timeout=2)["data"]
                    if any(m.get("id") == self.alias for m in models):
                        return
            except (OSError, RuntimeError, ValueError, http.client.HTTPException):
                pass
            time.sleep(.25)
        raise RuntimeError("Local reviewer timed out during startup.")

    def observe(self, pictures: bytes, audio: bytes, reason: str) -> dict:
        if self.process is None or self.process.poll() is not None:
            raise RuntimeError("Local reviewer stopped.")
        prompt = RESTART_PROMPT if reason == "spoken restart cue" else PAUSE_PROMPT
        with wave.open(io.BytesIO(audio), "rb") as recording:
            if (recording.getsampwidth(), recording.getnchannels()) != (2, 1):
                raise ValueError("Expected mono 16-bit review sound.")
            samples = np.frombuffer(recording.readframes(recording.getnframes()), dtype="<i2")
            if not samples.size:
                raise ValueError("The review recording was empty.")
            peak = max(int(samples.max()), -int(samples.min()))
        above_silence = peak > 32768 * 10 ** (SILENCE_DBFS / 20)
        if peak == 0:
            prompt += " Every sound sample in this interval is zero. Assess the pictures with silent audio."
        elif above_silence:
            prompt += " The recording contains an audible signal. Listen for its source."
        jpeg = base64.b64encode(pictures).decode("ascii")
        wav = base64.b64encode(audio).decode("ascii")
        content = [{"type": "text", "text": prompt},
                   {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + jpeg}},
                   {"type": "input_audio", "input_audio": {"format": "wav", "data": wav}}]
        response = self._request("/v1/chat/completions", {
            "model": self.alias, "messages": [{"role": "user", "content": content}],
            "temperature": 0, "seed": 1, "max_tokens": 256,
            "response_format": {"type": "json_schema", "json_schema": {"name": "review", "schema": SCHEMA}},
        })
        choice = response["choices"][0]
        if choice["finish_reason"] != "stop":
            raise ValueError("Local reviewer gave an incomplete answer.")
        answer = json.loads(choice["message"]["content"])
        if (not isinstance(answer, dict) or answer.get("classification") not in ("keep", "trim", "uncertain")
                or answer.get("sound") not in SOUNDS
                or not isinstance(answer.get("observation"), str) or not answer["observation"].strip()):
            raise ValueError("Local reviewer gave an unreadable answer.")
        sound, basis = answer["sound"], "model"
        if peak == 0:
            sound, basis = "quiet", "zero-valued samples"
        elif above_silence and sound == "quiet":
            # A missed word or beep cannot become silence just because the model missed it.
            sound, basis = "speech_or_sound", "signal above silence threshold"
        return {"sound": sound, "sound_basis": basis, "peak_pcm16": peak,
                "model_sound": answer["sound"], "classification": answer["classification"],
                "observation": answer["observation"][:500]}

    def close(self):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
