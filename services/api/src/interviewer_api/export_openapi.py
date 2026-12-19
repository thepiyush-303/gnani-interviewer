"""Write the OpenAPI document. Usage: ``python -m interviewer_api.export_openapi <out.json>``."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from interviewer_api.main import create_app
from interviewer_api.settings import ApiSettings


def render() -> str:
    app = create_app(ApiSettings(environment="test"))
    return json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: python -m interviewer_api.export_openapi <out.json>", file=sys.stderr)
        return 2
    out = Path(argv[1])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
