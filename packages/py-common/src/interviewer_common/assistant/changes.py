"""Proposed changes to a draft plan, and applying the ones a recruiter accepts (D26).

Every assistant result (first draft, redraft, chat edit) becomes a list of
``Change`` objects. The recruiter accepts or rejects each one. Nothing touches the
draft until ``apply_changes`` runs on the accepted ones.

Drafts are raw JSON (often not a valid plan yet while being edited), so this
module works on plain dictionaries and never raises on odd shapes.
"""

from __future__ import annotations

import copy
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from interviewer_common.plan.models import (
    Competency,
    InterviewSettings,
    Question,
    Role,
    ScreeningQuestion,
)


class ChangeOp(StrEnum):
    ADD = "add"
    REPLACE = "replace"
    REMOVE = "remove"


class ChangeSection(StrEnum):
    ROLE = "role"
    COMPETENCIES = "competencies"
    QUESTIONS = "questions"
    SCREENING = "screening"
    SETTINGS = "settings"


LIST_SECTIONS = (ChangeSection.COMPETENCIES, ChangeSection.QUESTIONS, ChangeSection.SCREENING)
OBJECT_SECTIONS = (ChangeSection.ROLE, ChangeSection.SETTINGS)

_ITEM_MODEL: dict[ChangeSection, type[BaseModel]] = {
    ChangeSection.COMPETENCIES: Competency,
    ChangeSection.QUESTIONS: Question,
    ChangeSection.SCREENING: ScreeningQuestion,
    ChangeSection.ROLE: Role,
    ChangeSection.SETTINGS: InterviewSettings,
}

_NOUN = {
    ChangeSection.COMPETENCIES: "competency",
    ChangeSection.QUESTIONS: "question",
    ChangeSection.SCREENING: "screening question",
}


class Change(BaseModel):
    """One proposed edit. ``before`` shows the target as it was when the change was made.

    For list sections (competencies, questions, screening) ``before`` and ``after``
    are whole items. For role and settings they hold only the fields that change.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    op: ChangeOp
    section: ChangeSection
    target_id: str | None = None
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    summary: str
    reason: str | None = None


class ChangeOutcome(StrEnum):
    APPLIED = "applied"
    STALE = "stale"
    """Someone changed the target since the suggestion was made, so it no longer applies."""


# ---------------------------------------------------------------- helpers


def as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def normalized(section: ChangeSection, value: Any) -> Any:
    """Compare items by meaning: fill defaults when the item is valid, drop an empty ``ai``."""
    model = _ITEM_MODEL[section]
    try:
        data = model.model_validate(value).model_dump(mode="json")
    except ValidationError:
        return value
    if isinstance(data, dict) and data.get("ai") is None:
        data.pop("ai", None)
    return data


def _items(plan: dict[str, Any], section: ChangeSection) -> list[Any]:
    value = plan.get(section.value)
    if not isinstance(value, list):
        value = []
        plan[section.value] = value
    return value


def _item_id(item: Any) -> str | None:
    if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]:
        return str(item["id"])
    return None


def _index_of(items: list[Any], item_id: str) -> int | None:
    return next((i for i, item in enumerate(items) if _item_id(item) == item_id), None)


def _label(section: ChangeSection, item: dict[str, Any] | None) -> str:
    if not item:
        return ""
    text = item.get("name") if section is ChangeSection.COMPETENCIES else item.get("text")
    if not isinstance(text, str) or not text.strip():
        text = str(item.get("id", ""))
    text = text.strip()
    return f"“{text[:57]}…”" if len(text) > 60 else f"“{text}”"


_FIELD_NAME = {
    "title": "job title",
    "level": "level",
    "duration_min": "length",
    "location": "location",
    "max_probes": "follow-ups per question",
    "warmup": "warm-up question",
    "practice_question": "practice question",
    "candidate_qa": "time for the candidate's questions",
}


def _summary(op: ChangeOp, section: ChangeSection, item: dict[str, Any] | None) -> str:
    if section in OBJECT_SECTIONS:
        names = [_FIELD_NAME.get(k, k.replace("_", " ")) for k in (item or {})]
        where = "the role" if section is ChangeSection.ROLE else "the interview settings"
        return f"Change {', '.join(names)} in {where}" if names else f"Change {where}"
    verb = {ChangeOp.ADD: "Add", ChangeOp.REPLACE: "Change", ChangeOp.REMOVE: "Remove"}[op]
    return f"{verb} {_NOUN[section]} {_label(section, item)}"


def make_change(
    seq: int,
    op: ChangeOp,
    section: ChangeSection,
    *,
    target_id: str | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    reason: str | None = None,
) -> Change:
    shown = after if op is not ChangeOp.REMOVE else before
    return Change(
        id=f"c{seq}",
        op=op,
        section=section,
        target_id=target_id,
        before=copy.deepcopy(before),
        after=copy.deepcopy(after),
        summary=_summary(op, section, shown),
        reason=reason,
    )


# ---------------------------------------------------------------- diff


def diff_plans(
    current: Any,
    proposed: dict[str, Any],
    *,
    reasons: dict[tuple[ChangeSection, str], str] | None = None,
) -> list[Change]:
    """The changes that turn ``current`` (a raw draft) into ``proposed`` (a full plan).

    Items are matched by id. Order: role, competencies, questions, screening, settings;
    inside a section, the proposed order, then removals.
    """
    cur: dict[str, Any] = current if isinstance(current, dict) else {}
    reasons = reasons or {}
    changes: list[Change] = []

    def add(change_op: ChangeOp, section: ChangeSection, **kwargs: Any) -> None:
        changes.append(make_change(len(changes) + 1, change_op, section, **kwargs))

    for section in (ChangeSection.ROLE, *LIST_SECTIONS, ChangeSection.SETTINGS):
        if section in OBJECT_SECTIONS:
            old = as_dict(cur.get(section.value))
            new = as_dict(proposed.get(section.value))
            fields = [k for k in new if old.get(k) != new[k]]
            if fields:
                add(
                    ChangeOp.REPLACE,
                    section,
                    before={k: old.get(k) for k in fields},
                    after={k: new[k] for k in fields},
                    reason=reasons.get((section, "")),
                )
            continue
        old_items = as_list(cur.get(section.value))
        old_by_id = {i: item for item in old_items if (i := _item_id(item))}
        new_ids = set()
        for item in as_list(proposed.get(section.value)):
            item_id = _item_id(item)
            if item_id is None:
                continue
            new_ids.add(item_id)
            if item_id not in old_by_id:
                add(
                    ChangeOp.ADD,
                    section,
                    target_id=item_id,
                    after=item,
                    reason=reasons.get((section, item_id)),
                )
            elif normalized(section, old_by_id[item_id]) != normalized(section, item):
                add(
                    ChangeOp.REPLACE,
                    section,
                    target_id=item_id,
                    before=old_by_id[item_id],
                    after=item,
                    reason=reasons.get((section, item_id)),
                )
        for item_id, item in old_by_id.items():
            if item_id not in new_ids:
                add(
                    ChangeOp.REMOVE,
                    section,
                    target_id=item_id,
                    before=item,
                    reason=reasons.get((section, item_id)),
                )
    return changes


# ---------------------------------------------------------------- apply


def unlink_competency(plan: dict[str, Any], competency: dict[str, Any]) -> None:
    """Questions stop referring to a removed competency and its signals (decisions.md D18)."""
    competency_id = competency.get("id")
    signal_ids = {s.get("id") for s in competency.get("signals") or [] if isinstance(s, dict)}
    for question in _items(plan, ChangeSection.QUESTIONS):
        if not isinstance(question, dict):
            continue
        ids = question.get("competency_ids")
        if isinstance(ids, list) and competency_id in ids:
            question["competency_ids"] = [c for c in ids if c != competency_id]
        signals = question.get("expected_signals")
        if isinstance(signals, list):
            question["expected_signals"] = [s for s in signals if s not in signal_ids]


def apply_changes(
    plan: Any,
    changes: list[Change],
    *,
    base: Any,
    earlier: list[Change] | tuple[Change, ...] = (),
) -> tuple[dict[str, Any], dict[str, ChangeOutcome]]:
    """Apply ``changes`` in order to a copy of ``plan`` (the draft as it is now).

    ``base`` is the draft the suggestions were made against, and ``earlier`` the
    changes from the same suggestion list already applied. Together they give the
    state each target *should* be in; a change whose target differs from that (a
    person edited, removed or added it meanwhile) is skipped and reported
    ``stale``, so nobody's own edits are overwritten. Side effects of earlier
    accepted changes, such as a removed competency unlinking a question, don't
    count as edits.
    """
    out: dict[str, Any] = copy.deepcopy(plan) if isinstance(plan, dict) else {}
    expected: dict[str, Any] = copy.deepcopy(base) if isinstance(base, dict) else {}
    for change in earlier:
        _apply_one(expected, change, reference=None)
    outcomes: dict[str, ChangeOutcome] = {}
    for change in changes:
        ok = _apply_one(out, change, reference=expected)
        outcomes[change.id] = ChangeOutcome.APPLIED if ok else ChangeOutcome.STALE
        if ok:
            _apply_one(expected, change, reference=None)
    return out, outcomes


def _apply_one(plan: dict[str, Any], change: Change, *, reference: dict[str, Any] | None) -> bool:
    """Apply one change. With a ``reference`` state, refuse when the target differs from it."""
    section = change.section
    if section in OBJECT_SECTIONS:
        obj = plan.get(section.value)
        if not isinstance(obj, dict):
            obj = {}
            plan[section.value] = obj
        after = change.after or {}
        if reference is not None:
            ref = as_dict(reference.get(section.value))
            if any(obj.get(k) != ref.get(k) for k in after):
                return False
        obj.update(copy.deepcopy(after))
        return True

    items = _items(plan, section)
    target = change.target_id
    if change.op is ChangeOp.ADD:
        if change.after is None or target is None or _index_of(items, target) is not None:
            return False
        items.append(copy.deepcopy(change.after))
        return True

    if target is None:
        return False
    index = _index_of(items, target)
    if index is None:
        return False
    if reference is not None:
        ref_items = as_list(reference.get(section.value))
        ref_index = _index_of(ref_items, target)
        if ref_index is None or normalized(section, items[index]) != normalized(
            section, ref_items[ref_index]
        ):
            return False
    if change.op is ChangeOp.REPLACE:
        if change.after is None:
            return False
        items[index] = copy.deepcopy(change.after)
        return True
    removed = items.pop(index)
    if section is ChangeSection.COMPETENCIES and isinstance(removed, dict):
        unlink_competency(plan, removed)
    return True
