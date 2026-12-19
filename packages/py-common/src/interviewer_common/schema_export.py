"""Export the Interview Plan JSON Schema.

Usage: ``python -m interviewer_common.schema_export <output.json>``
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from interviewer_common.plan.models import SCHEMA_VERSION, InterviewPlan

SCHEMA_ID = f"https://schemas.gnani-interviewer.local/interview-plan.v{SCHEMA_VERSION}.json"


def interview_plan_schema() -> dict[str, Any]:
    schema = InterviewPlan.model_json_schema()
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": SCHEMA_ID, **schema}


def render() -> str:
    return json.dumps(interview_plan_schema(), indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: python -m interviewer_common.schema_export <output.json>", file=sys.stderr)
        return 2
    out = Path(argv[1])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
