"""Pinned model assets. Downloads contain only public weights, never input media."""
import hashlib
import os
import tempfile
import urllib.request
from pathlib import Path

import numpy as np
import onnxruntime as ort
from faster_whisper import WhisperModel
from tokenizers import Tokenizer

from .types import Word

# Model versions and file hashes make setup repeatable and safe to retry offline.
ASSETS = {
    "whisper": ("Systran/faster-whisper-base", "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66", {
        "config.json": "56a6d8110d311f19c8f0471e562832c7527f146b567275bfca59fcf7c184da9a",
        "tokenizer.json": "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab",
        "vocabulary.txt": "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913",
        "model.bin": "d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9",
    }),
    "reviewer": ("ggml-org/gemma-4-E2B-it-GGUF", "2a8538c2e2d4687953a86c422c7c623cfd022880", {
        "gemma-4-E2B-it-Q4_0.gguf": "8e30dff3ac4c8434c49a7036fa15564bdbb6044e42bf04550bf1a096ad7e6a52",
        "mmproj-gemma-4-E2B-it-Q8_0.gguf": "042cc2561806cd3b5cb5efb25cab76911e3100c43cc09d854904f921924b1429",
    }),
    "topics": ("Xenova/all-MiniLM-L6-v2", "751bff37182d3f1213fa05d7196b954e230abad9", {
        "tokenizer.json": "da0e79933b9ed51798a3ae27893d3c5fa4a201126cef75586296df9b4d2c62a0",
        "onnx/model_quantized.onnx": "afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1",
    }),
}


def digest(path: Path) -> str:
    with path.open("rb") as asset:
        return hashlib.file_digest(asset, "sha256").hexdigest()


def verified_asset(path: Path, url: str, expected: str, progress=print) -> Path:
    if path.is_file() and digest(path) == expected:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    progress(f"Downloading {path.name} for local use...")
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as dest:
            tmp = Path(dest.name)
            checksum = hashlib.sha256()
            with urllib.request.urlopen(url, timeout=90) as response:
                next_update = 128_000_000
                while chunk := response.read(1024 * 1024):
                    dest.write(chunk)
                    checksum.update(chunk)
                    if dest.tell() >= next_update:
                        progress(f"Downloading {path.name}: {dest.tell() // 1_000_000} MB received")
                        next_update += 128_000_000
        if checksum.hexdigest() != expected:
            raise ValueError("the download did not match its SHA-256 checksum")
        tmp.replace(path)
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Could not prepare {path.name}. Check your connection and rerun. {exc}") from exc
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
    return path


def model_dir(cache: Path, key: str, progress=print) -> Path:
    repo, version, files = ASSETS[key]
    root = cache / key
    for name, expected in files.items():
        verified_asset(root / name, f"https://huggingface.co/{repo}/resolve/{version}/{name}", expected, progress)
    return root


def load_whisper(cache: Path) -> WhisperModel:
    return WhisperModel(str(model_dir(cache, "whisper")), device="cpu", compute_type="int8",
                        cpu_threads=min(4, os.cpu_count() or 1), local_files_only=True)


def transcribe(model: WhisperModel, audio: Path, seconds: float) -> tuple[list[Word], str]:
    segments, info = model.transcribe(str(audio), word_timestamps=True, beam_size=5,
                                     vad_filter=True, condition_on_previous_text=False)
    words = []
    for segment in segments:
        if segment.text.strip() and not segment.words:
            return [], info.language
        for w in segment.words or ():
            start, end = max(0.0, float(w.start)), min(seconds, float(w.end))
            if (not np.isfinite([start, end, w.probability]).all() or end < start or
                    start > seconds or (words and start < words[-1].start)):
                return [], info.language
            if w.word.strip():
                words.append(Word(w.word.strip(), start, end, float(w.probability)))
    return words, info.language


def topic_vectors(cache: Path, texts: list[str]) -> np.ndarray:
    """Encode openings/endings with MiniLM, masked mean pooling and unit length."""
    root = model_dir(cache, "topics")
    tokenizer = Tokenizer.from_file(str(root / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=128)
    tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = min(4, os.cpu_count() or 1)
    session = ort.InferenceSession(str(root / "onnx" / "model_quantized.onnx"),
                                   sess_options=opts, providers=["CPUExecutionProvider"])
    vectors = []
    for i in range(0, len(texts), 16):
        encoded = tokenizer.encode_batch(texts[i:i + 16])
        ids = np.asarray([e.ids for e in encoded], dtype=np.int64)
        mask = np.asarray([e.attention_mask for e in encoded], dtype=np.int64)
        hidden = session.run(["last_hidden_state"], {
            "input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids),
        })[0]
        means = (hidden * mask[:, :, None]).sum(axis=1) / mask.sum(axis=1)[:, None]
        vectors.extend(means / np.maximum(np.linalg.norm(means, axis=1, keepdims=True), 1e-12))
    return np.asarray(vectors)
