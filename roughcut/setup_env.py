"""Install or update this checkout's pinned packages before launching on Windows."""
import hashlib
from pathlib import Path
import subprocess
import sys


def main():
    root = Path(__file__).resolve().parents[1]
    if Path(sys.prefix).resolve() != (root / ".venv").resolve():
        sys.exit("Please start RoughCut using RoughCut.cmd or edit.cmd.")
    requirements = root / "requirements.txt"
    fingerprint = hashlib.sha256(requirements.read_bytes()).hexdigest()
    stamp = Path(sys.prefix) / "roughcut-ready"
    if stamp.is_file() and stamp.read_text(encoding="ascii").strip() == fingerprint:
        return 0
    print("Installing RoughCut's local tools. First setup can take a few minutes.", flush=True)
    result = subprocess.run([sys.executable, "-m", "pip", "--disable-pip-version-check",
                             "install", "-r", str(requirements)])
    if result.returncode == 0:
        stamp.write_text(fingerprint, encoding="ascii")
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
