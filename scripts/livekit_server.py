"""Run a local LiveKit server for development (decisions.md D50).

Downloads the pinned release once into ``tools/livekit/`` (git-ignored), checks it
against the SHA-256 written below, then starts it in development mode, which uses
the public development credentials ``devkey`` / ``secret`` and listens on
127.0.0.1:7880. Stop it with Ctrl+C.
"""

from __future__ import annotations

import hashlib
import os
import platform
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = "1.14.1"
# From the release's published checksums (github.com/livekit/livekit/releases/tag/v1.14.1).
SHA256 = {
    "amd64": "29343c0fec9fd0ef87e68fd339eb7aae4b8c9c22217db7b5695bb0290f91eb54",
    "arm64": "b1c0e69aee187f43b31bf819abd269458a1d592cea10a6b2e7b839739740d21b",
}
TOOLS = ROOT / "tools" / "livekit" / VERSION
BINARY = TOOLS / "livekit-server"


def _arch() -> str:
    machine = platform.machine().lower()
    return {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(
        machine, machine
    )


def install() -> Path:
    if BINARY.exists():
        return BINARY
    arch = _arch()
    if sys.platform != "linux" or arch not in SHA256:
        sys.exit(
            "This script downloads the Linux build only. On macOS: `brew install livekit`, "
            "then run `livekit-server --dev --bind 127.0.0.1`."
        )
    name = f"livekit_{VERSION}_linux_{arch}.tar.gz"
    url = f"https://github.com/livekit/livekit/releases/download/v{VERSION}/{name}"
    print(f"downloading LiveKit server {VERSION} ({arch}) ...")
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / name
        urllib.request.urlretrieve(url, archive)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        if digest != SHA256[arch]:
            sys.exit(f"checksum mismatch for {name}: refusing to install it")
        with tarfile.open(archive) as tar:
            member = tar.getmember("livekit-server")
            TOOLS.mkdir(parents=True, exist_ok=True)
            tar.extract(member, TOOLS, filter="data")
    BINARY.chmod(0o755)
    print(f"installed {BINARY.relative_to(ROOT)}")
    return BINARY


def main() -> None:
    binary = install()
    if "--install-only" in sys.argv:
        return
    args = [str(binary), "--dev", "--bind", "127.0.0.1"]
    print("LiveKit server on ws://127.0.0.1:7880 (development keys). Ctrl+C stops it.")
    os.execv(args[0], args)


if __name__ == "__main__":
    main()
