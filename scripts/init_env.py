"""Create ``.env`` from ``.env.example`` with fresh local secrets. Never overwrites."""

from __future__ import annotations

import base64
import re
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLACEHOLDER_PASSWORD = "change-me-dev-only"


def _key() -> str:
    return base64.b64encode(secrets.token_bytes(32)).decode("ascii")


def render(example: str) -> str:
    out = re.sub(r"^KEK_B64=$", f"KEK_B64={_key()}", example, flags=re.M)
    out = re.sub(r"^BLIND_INDEX_KEY_B64=$", f"BLIND_INDEX_KEY_B64={_key()}", out, flags=re.M)
    # token_hex: no characters that need escaping in a URL.
    return out.replace(PLACEHOLDER_PASSWORD, secrets.token_hex(16))


def main() -> int:
    target = ROOT / ".env"
    if target.exists():
        print(".env already exists; leaving it alone (delete it to regenerate).")
        return 0
    target.write_text(render((ROOT / ".env.example").read_text()), encoding="utf-8")
    target.chmod(0o600)
    print("wrote .env with a new KEK, blind-index key and runtime DB password")
    return 0


if __name__ == "__main__":
    sys.exit(main())
