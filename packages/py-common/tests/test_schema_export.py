from __future__ import annotations

import json
from pathlib import Path

from interviewer_common.schema_export import render

COMMITTED = Path(__file__).resolve().parents[1] / "schema" / "interview-plan.v1.schema.json"


def test_committed_schema_is_up_to_date() -> None:
    assert COMMITTED.exists(), "run `make gen`"
    assert COMMITTED.read_text(encoding="utf-8") == render(), "schema drifted: run `make gen`"


def test_schema_shape() -> None:
    schema = json.loads(render())
    assert schema["$id"].endswith("interview-plan.v1.json")
    assert schema["additionalProperties"] is False
    assert {"role", "competencies", "questions"} <= set(schema["required"])
