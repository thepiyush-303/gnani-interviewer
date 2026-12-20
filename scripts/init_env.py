"""Create ``.env`` from ``.env.example`` with fresh local secrets.

If ``.env`` exists, only settings it doesn't have yet are appended (with fresh
secrets where the example leaves them empty). Existing lines are never changed,
and no value is printed.
"""

from __future__ import annotations

import base64
import re
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLACEHOLDER_PASSWORD = "change-me-dev-only"
KEY_LINE = re.compile(r"^([A-Z][A-Z0-9_]*)=", re.M)


def _key() -> str:
    return base64.b64encode(secrets.token_bytes(32)).decode("ascii")


def render(example: str) -> str:
    out = re.sub(r"^KEK_B64=$", f"KEK_B64={_key()}", example, flags=re.M)
    out = re.sub(r"^BLIND_INDEX_KEY_B64=$", f"BLIND_INDEX_KEY_B64={_key()}", out, flags=re.M)
    # token_hex: no characters that need escaping in a URL or a header.
    out = re.sub(r"^AGENT_API_TOKEN=$", f"AGENT_API_TOKEN={secrets.token_hex(32)}", out, flags=re.M)
    return out.replace(PLACEHOLDER_PASSWORD, secrets.token_hex(16))


def missing_lines(current: str, example: str) -> list[str]:
    """Example lines (rendered) for settings the current file doesn't mention."""
    have = set(KEY_LINE.findall(current))
    return [
        line
        for line in render(example).splitlines()
        if (m := KEY_LINE.match(line)) is not None and m.group(1) not in have
    ]


def main() -> int:
    target = ROOT / ".env"
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    if not target.exists():
        target.write_text(render(example), encoding="utf-8")
        target.chmod(0o600)
        print("wrote .env with a new KEK, blind-index key, runtime DB password and agent token")
        return 0
    current = target.read_text(encoding="utf-8")
    added = missing_lines(current, example)
    if not added:
        print(".env already has every setting; nothing changed.")
        return 0
    with target.open("a", encoding="utf-8") as f:
        f.write(("" if current.endswith("\n") else "\n") + "\n# Added by `make env`\n")
        f.write("\n".join(added) + "\n")
    names = ", ".join(line.split("=", 1)[0] for line in added)
    print(f"added to .env (existing lines unchanged): {names}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
