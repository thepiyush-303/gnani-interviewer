"""What the AI returns, and how it becomes plan items (decisions.md Q5, D26, D27).

The AI does not write plan JSON directly. It returns these smaller shapes:

- a **library id** when a library item fits (our code copies the reviewed library
  wording word for word, so the AI can't drift from it, and it costs fewer tokens);
- an **existing id** to keep an item already in the plan and change only its weight,
  links or timing;
- a **custom** item only when nothing in the library fits. Custom items carry
  ``ai`` provenance and must be marked reviewed before publishing (D27).

The shapes avoid JSON Schema features that structured outputs don't support
(length limits, number ranges, ``oneOf``, recursion): every field is required,
optional ones are nullable, and the full plan rules are checked afterwards.
"""

from __future__ import annotations

import copy
import itertools
import re
import string
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from interviewer_common.assistant.changes import (
    Change,
    ChangeOp,
    ChangeSection,
    as_dict,
    as_list,
    diff_plans,
    make_change,
)
from interviewer_common.assistant.library_draft import rebalance
from interviewer_common.library.loader import Library
from interviewer_common.plan.models import (
    FAMILY_LEVELS,
    LEVEL_BAND,
    AiOrigin,
    Anchors,
    Competency,
    InterviewSettings,
    LevelBand,
    Probe,
    ProbeType,
    Question,
    QuestionSource,
    QuestionType,
    RoleFamily,
    RoleLevel,
    ScreeningQuestion,
    Signal,
)


class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------- shapes the AI returns


class AiSignal(_Out):
    id: str
    """Like ``CS+1`` (positive) or ``CS-1`` (negative): 1-4 capital letters, + or -, a number."""
    text: str


class AiAnchors(_Out):
    below_bar: str
    partially_meets: str
    meets: str
    exceeds: str


class AiCustomCompetency(_Out):
    id: str
    name: str
    definition: str
    signals: list[AiSignal]
    anchors: AiAnchors
    insufficient_evidence: str


class AiCompetencyPick(_Out):
    """Exactly one of ``existing_id``, ``library_id`` and ``custom`` is set."""

    existing_id: str | None
    library_id: str | None
    custom: AiCustomCompetency | None
    weight: int
    must_pass: bool
    job_relatedness: str


class AiProbe(_Out):
    type: ProbeType
    text: str


class AiCustomQuestion(_Out):
    id: str
    type: QuestionType
    text: str
    variants: list[str]
    probes: list[AiProbe]
    expected_signals: list[str]
    difficulty: int
    adapted_from: str | None
    """Library question id it rewords, if any."""


class AiQuestionPick(_Out):
    """Exactly one of ``existing_id``, ``library_id`` and ``custom`` is set."""

    existing_id: str | None
    library_id: str | None
    custom: AiCustomQuestion | None
    competency_ids: list[str]
    must_cover: bool
    time_alloc_s: int


class AiBiasFinding(_Out):
    text: str
    """The words exactly as they appear in the job description."""
    why: str
    suggestion: str


class AiJdAnalysis(_Out):
    summary: str
    responsibilities: list[str]
    must_have_skills: list[str]
    nice_to_have_skills: list[str]
    level_signals: list[str]
    bias_findings: list[AiBiasFinding]


class AiDraft(_Out):
    """Reply to "draft an interview plan from this job description"."""

    jd_analysis: AiJdAnalysis
    competencies: list[AiCompetencyPick]
    questions: list[AiQuestionPick]
    screening_ids: list[str]
    notes: list[str]


class AiChatOp(StrEnum):
    ADD = "add"
    REPLACE = "replace"
    REMOVE = "remove"


class AiRoleEdit(_Out):
    title: str | None
    level: RoleLevel | None
    duration_min: int | None


class AiSettingsEdit(_Out):
    max_probes: int | None
    warmup: bool | None
    practice_question: bool | None
    candidate_qa: bool | None


class AiChatChange(_Out):
    op: AiChatOp
    section: ChangeSection
    target_id: str | None
    """The item replaced or removed. Null for add, role and settings."""
    competency: AiCompetencyPick | None
    question: AiQuestionPick | None
    screening_id: str | None
    role: AiRoleEdit | None
    settings: AiSettingsEdit | None
    reason: str


class AiChatReply(_Out):
    """Reply to a chat message: a short answer plus proposed changes."""

    reply: str
    changes: list[AiChatChange]


# ---------------------------------------------------------------- JSON Schema for the API

_UNSUPPORTED = frozenset(
    {
        "default",
        "minLength",
        "maxLength",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minItems",
        "maxItems",
        "uniqueItems",
        "pattern",
        "minProperties",
        "maxProperties",
    }
)


def structured_output_schema(model: type[BaseModel]) -> dict[str, Any]:
    """The model's JSON Schema, trimmed to what structured outputs accept.

    Removed constraints are still enforced: the reply is parsed with the Pydantic
    model and then checked against the full plan rules.
    """

    def clean(node: Any) -> Any:
        if isinstance(node, dict):
            out = {}
            for key, value in node.items():
                if key in _UNSUPPORTED:
                    continue
                out["anyOf" if key == "oneOf" else key] = clean(value)
            if out.get("type") == "object" or "properties" in out:
                out["additionalProperties"] = False
            return out
        if isinstance(node, list):
            return [clean(v) for v in node]
        return node

    result: dict[str, Any] = clean(model.model_json_schema())
    return result


def unsupported_keywords(schema: Any) -> set[str]:
    """Keywords in ``schema`` that structured outputs reject (used by tests)."""
    found: set[str] = set()
    if isinstance(schema, dict):
        for key, value in schema.items():
            if key in _UNSUPPORTED or key == "oneOf":
                found.add(key)
            if key == "additionalProperties" and value is not False:
                found.add("additionalProperties")
            found |= unsupported_keywords(value)
        if (schema.get("type") == "object" or "properties" in schema) and schema.get(
            "additionalProperties"
        ) is not False:
            found.add("additionalProperties")
    elif isinstance(schema, list):
        for value in schema:
            found |= unsupported_keywords(value)
    return found


# ---------------------------------------------------------------- turning replies into items

_ID_CHARS = re.compile(r"[^a-z0-9_]+")
_SIGNAL_ID = re.compile(r"^[A-Z]{1,4}[+-][0-9]{1,2}$")


def _clean_id(raw: str, taken: set[str], fallback: str) -> str:
    base = _ID_CHARS.sub("_", raw.strip().lower()).strip("_")
    if not base or not base[0].isalpha():
        base = f"{fallback}_{base}".strip("_")
    base = base[:60]
    if len(base) < 2:
        base = fallback
    candidate, n = base, 2
    while candidate in taken:
        candidate = f"{base[:58]}_{n}"
        n += 1
    taken.add(candidate)
    return candidate


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _dump(model: BaseModel) -> dict[str, Any]:
    data = model.model_dump(mode="json")
    if data.get("ai") is None:
        data.pop("ai", None)
    return data


def _short_error(exc: ValidationError) -> str:
    first = exc.errors(include_url=False)[0]
    where = ".".join(str(p) for p in first["loc"])
    return f"{where}: {first['msg']}" if where else str(first["msg"])


def _item_ids(items: Any) -> set[str]:
    if not isinstance(items, list):
        return set()
    return {i["id"] for i in items if isinstance(i, dict) and isinstance(i.get("id"), str)}


def _signal_ids(comp: Any) -> set[str]:
    if not isinstance(comp, dict):
        return set()
    return {
        s["id"]
        for s in comp.get("signals") or []
        if isinstance(s, dict) and isinstance(s.get("id"), str)
    }


@dataclass
class Assembler:
    """Builds plan items from AI picks, against the current draft and the library."""

    library: Library
    band: LevelBand
    origin: AiOrigin
    current: dict[str, Any]
    notes: list[str] = field(default_factory=list)
    used_signals: set[str] = field(default_factory=set)
    used_prefixes: set[str] = field(default_factory=set)
    signal_map: dict[str, str] = field(default_factory=dict)
    """AI signal id -> id used in the plan, when a clash forced a rename."""
    comp_map: dict[str, str] = field(default_factory=dict)
    """AI competency id -> id used in the plan."""

    def current_item(self, section: ChangeSection, item_id: str | None) -> dict[str, Any] | None:
        items = self.current.get(section.value)
        if item_id is None or not isinstance(items, list):
            return None
        return next((i for i in items if isinstance(i, dict) and i.get("id") == item_id), None)

    def reserve_signals(self, comp: dict[str, Any]) -> None:
        for sid in _signal_ids(comp):
            self.used_signals.add(sid)
            self.used_prefixes.add(re.split(r"[+-]", sid)[0])

    # -------------------------------------------------- competencies

    def competency(self, pick: AiCompetencyPick, *, taken_ids: set[str]) -> dict[str, Any] | None:
        relatedness = _clip(pick.job_relatedness, 500)
        if len(relatedness) < 10:
            relatedness = (
                "Suggested by the AI assistant. Add the line from the job description it "
                "comes from."
            )
        weight = min(100, max(1, pick.weight))

        if pick.existing_id is not None:
            existing = self.current_item(ChangeSection.COMPETENCIES, pick.existing_id)
            if existing is None:
                self.notes.append(
                    f"Skipped a change to “{pick.existing_id}”: it isn't in the plan."
                )
                return None
            item = copy.deepcopy(existing)
            item.update(weight=weight, must_pass=pick.must_pass, job_relatedness=relatedness)
            taken_ids.add(pick.existing_id)
            self.comp_map[pick.existing_id] = pick.existing_id
            return item

        if pick.library_id is not None:
            lc = self.library.competencies.get(pick.library_id)
            if lc is None or self.band not in lc.anchors:
                self.notes.append(
                    f"Skipped library competency “{pick.library_id}”: "
                    + ("it doesn't exist." if lc is None else "it has no rubric for this level.")
                )
                return None
            if lc.id in taken_ids:
                return None
            taken_ids.add(lc.id)
            self.comp_map[lc.id] = lc.id
            return _dump(
                Competency(
                    id=lc.id,
                    library_ref=lc.ref,
                    name=lc.name,
                    definition=lc.definition,
                    weight=weight,
                    must_pass=pick.must_pass,
                    job_relatedness=relatedness,
                    signals=lc.signals,
                    anchors=lc.anchors[self.band],
                    insufficient_evidence=lc.insufficient_evidence,
                    language_skill=lc.language_skill,
                )
            )

        if pick.custom is None:
            self.notes.append("Skipped a competency the AI suggested without any content.")
            return None
        custom = pick.custom
        new_id = _clean_id(custom.id or custom.name, taken_ids, "competency")
        self.comp_map[custom.id] = new_id
        signals = self._custom_signals(custom)
        try:
            comp = Competency(
                id=new_id,
                library_ref=None,
                name=_clip(custom.name, 80),
                definition=_clip(custom.definition, 500),
                weight=weight,
                must_pass=pick.must_pass,
                job_relatedness=relatedness,
                signals=signals,
                anchors=Anchors(
                    **{k: _clip(v, 600) for k, v in custom.anchors.model_dump().items()}
                ),
                insufficient_evidence=_clip(custom.insufficient_evidence, 400),
                ai=self.origin,
            )
        except ValidationError as exc:
            taken_ids.discard(new_id)
            self.notes.append(
                f"Left out the suggested competency “{custom.name}” ({_short_error(exc)})."
            )
            return None
        return _dump(comp)

    def _custom_signals(self, custom: AiCustomCompetency) -> list[Signal]:
        """Keep the AI's signal ids unless they clash or are malformed; then renumber."""
        given = [s for s in custom.signals if s.text.strip()][:12]
        ids = [s.id.strip().upper() for s in given]
        prefixes = {re.split(r"[+-]", i)[0] for i in ids}
        ok = (
            len(prefixes) == 1
            and all(_SIGNAL_ID.match(i) for i in ids)
            and len(set(ids)) == len(ids)
            and not (set(ids) & self.used_signals)
            and not (prefixes & self.used_prefixes)
        )
        if ok:
            out = [Signal(id=i, text=_clip(s.text, 300)) for i, s in zip(ids, given, strict=True)]
        else:
            prefix = self._new_prefix(custom.name)
            plus = minus = 0
            out = []
            for raw_id, s in zip(ids, given, strict=True):
                negative = "-" in raw_id
                if negative:
                    minus += 1
                    new = f"{prefix}-{minus}"
                else:
                    plus += 1
                    new = f"{prefix}+{plus}"
                self.signal_map[raw_id] = new
                out.append(Signal(id=new, text=_clip(s.text, 300)))
        for sig in out:
            self.used_signals.add(sig.id)
            self.used_prefixes.add(re.split(r"[+-]", sig.id)[0])
        return out

    def _new_prefix(self, name: str) -> str:
        letters = "".join(w[0] for w in re.findall(r"[A-Za-z]+", name)).upper() or "X"
        base = (letters + "X")[:2] if len(letters) < 2 else letters[:3]
        upper = string.ascii_uppercase
        options = itertools.chain(
            [base],
            (base[:2] + a for a in upper),
            ("".join(t) for t in itertools.product(upper, repeat=3)),
        )
        return next(p for p in options if p not in self.used_prefixes)

    # -------------------------------------------------- questions

    def question(
        self,
        pick: AiQuestionPick,
        *,
        plan_comps: dict[str, dict[str, Any]],
        taken_ids: set[str],
    ) -> dict[str, Any] | None:
        comp_ids = []
        for cid in pick.competency_ids:
            mapped = self.comp_map.get(cid, cid)
            if mapped in plan_comps and mapped not in comp_ids:
                comp_ids.append(mapped)
        comp_ids = comp_ids[:2]
        label = pick.existing_id or pick.library_id or (pick.custom.id if pick.custom else "?")
        if not comp_ids:
            self.notes.append(
                f"Left out question “{label}”: it isn't linked to a competency in the plan."
            )
            return None
        allowed_signals = set().union(*(_signal_ids(plan_comps[c]) for c in comp_ids))
        time = min(900, max(60, pick.time_alloc_s))

        if pick.existing_id is not None:
            existing = self.current_item(ChangeSection.QUESTIONS, pick.existing_id)
            if existing is None:
                self.notes.append(
                    f"Skipped a change to “{pick.existing_id}”: it isn't in the plan."
                )
                return None
            item = copy.deepcopy(existing)
            signals = as_list(item.get("expected_signals"))
            item.update(
                competency_ids=comp_ids,
                must_cover=pick.must_cover,
                time_alloc_s=time,
                expected_signals=[s for s in signals if s in allowed_signals],
            )
            taken_ids.add(pick.existing_id)
            return item

        if pick.library_id is not None:
            lq = self.library.questions.get(pick.library_id)
            if lq is None or lq.id in taken_ids:
                if lq is None:
                    self.notes.append(
                        f"Skipped library question “{pick.library_id}”: it doesn't exist."
                    )
                return None
            taken_ids.add(lq.id)
            return _dump(
                Question(
                    id=lq.id,
                    library_ref=lq.ref,
                    competency_ids=comp_ids,
                    type=lq.type,
                    source=QuestionSource.LIBRARY,
                    text=lq.text,
                    variants=lq.variants,
                    must_cover=pick.must_cover,
                    time_alloc_s=time,
                    difficulty=lq.difficulty,
                    probes=lq.probes,
                    expected_signals=[s for s in lq.expected_signals if s in allowed_signals],
                )
            )

        if pick.custom is None:
            self.notes.append("Skipped a question the AI suggested without any content.")
            return None
        custom = pick.custom
        new_id = _clean_id(custom.id or "question", taken_ids, "question")
        adapted = self.library.questions.get(custom.adapted_from or "")
        signals = []
        for raw in custom.expected_signals:
            sid = self.signal_map.get(raw.strip().upper(), raw.strip().upper())
            if sid in allowed_signals and sid not in signals:
                signals.append(sid)
        try:
            q = Question(
                id=new_id,
                library_ref=adapted.ref if adapted else None,
                competency_ids=comp_ids,
                type=custom.type,
                source=QuestionSource.AI_GENERATED,
                text=_clip(custom.text, 400),
                variants=[_clip(v, 400) for v in custom.variants if v.strip()][:5],
                must_cover=pick.must_cover,
                time_alloc_s=time,
                difficulty=min(3, max(1, custom.difficulty)),
                probes=[Probe(type=p.type, text=_clip(p.text, 300)) for p in custom.probes][:6],
                expected_signals=signals[:12],
                ai=self.origin,
            )
        except ValidationError as exc:
            taken_ids.discard(new_id)
            self.notes.append(f"Left out a suggested question ({_short_error(exc)}).")
            return None
        return _dump(q)

    # -------------------------------------------------- screening

    def screening(self, screening_id: str, *, taken_ids: set[str]) -> dict[str, Any] | None:
        ls = self.library.screening.get(screening_id)
        if ls is None:
            self.notes.append(
                f"Skipped screening question “{screening_id}”: it isn't in the library."
            )
            return None
        if ls.id in taken_ids:
            return None
        taken_ids.add(ls.id)
        return _dump(
            ScreeningQuestion(
                id=ls.id,
                library_ref=ls.ref,
                text=ls.text,
                answer_type=ls.answer_type,
                options=ls.options,
                flag_if=ls.flag_if,
            )
        )


def _band_of(current: dict[str, Any]) -> LevelBand:
    try:
        return LEVEL_BAND[RoleLevel(str(as_dict(current.get("role")).get("level")))]
    except ValueError:
        return LevelBand.MID


def base_plan(current: Any) -> dict[str, Any]:
    """The parts of the draft a draft run keeps as they are (role, settings, résumé slots...)."""
    cur = current if isinstance(current, dict) else {}
    return {
        "schema_version": 1,
        "role": copy.deepcopy(cur.get("role") or {}),
        "competencies": [],
        "questions": [],
        "resume_slots": copy.deepcopy(cur.get("resume_slots") or []),
        "screening": [],
        "settings": copy.deepcopy(
            cur.get("settings") or InterviewSettings().model_dump(mode="json")
        ),
        "scheduling": copy.deepcopy(cur.get("scheduling") or {}),
        "consent_profile": cur.get("consent_profile", "india_default@1"),
    }


def assemble_draft(
    ai: AiDraft, *, current: Any, library: Library, origin: AiOrigin
) -> tuple[dict[str, Any], list[Change], list[str]]:
    """Proposed plan, the changes from the current draft, and notes for the recruiter."""
    cur = current if isinstance(current, dict) else {}
    asm = Assembler(library=library, band=_band_of(cur), origin=origin, current=cur)
    proposed = base_plan(cur)

    comp_ids: set[str] = set()
    comps: list[dict[str, Any]] = []
    # Library and existing items first, so custom signal ids can avoid theirs.
    ordered = sorted(ai.competencies, key=lambda p: p.custom is not None)
    built: dict[int, dict[str, Any]] = {}
    for pick in ordered:
        item = asm.competency(pick, taken_ids=comp_ids)
        if item is not None:
            asm.reserve_signals(item)
            built[id(pick)] = item
    comps = [built[id(p)] for p in ai.competencies if id(p) in built]
    weights = [int(c.get("weight", 1)) for c in comps]
    if comps and sum(weights) != 100:
        for c, w in zip(comps, rebalance(weights), strict=True):
            c["weight"] = w
        asm.notes.append("Adjusted the weights so they add up to 100.")
    proposed["competencies"] = comps

    plan_comps = {c["id"]: c for c in comps}
    flow_ids: set[str] = set()
    for qpick in ai.questions:
        q = asm.question(qpick, plan_comps=plan_comps, taken_ids=flow_ids)
        if q is not None:
            proposed["questions"].append(q)
    for sid in ai.screening_ids:
        s = asm.screening(sid, taken_ids=flow_ids)
        if s is not None:
            proposed["screening"].append(s)

    changes = diff_plans(cur, proposed)
    return proposed, changes, asm.notes + [n for n in ai.notes if n.strip()][:5]


def assemble_chat(
    ai: AiChatReply, *, current: Any, library: Library, origin: AiOrigin
) -> tuple[list[Change], list[str]]:
    """Changes proposed by a chat reply, relative to the current draft."""
    cur = current if isinstance(current, dict) else {}
    asm = Assembler(library=library, band=_band_of(cur), origin=origin, current=cur)
    for comp in as_list(cur.get("competencies")):
        if isinstance(comp, dict):
            asm.reserve_signals(comp)
    comp_ids = _item_ids(cur.get("competencies"))
    flow_ids = _item_ids(cur.get("questions")) | _item_ids(cur.get("screening"))
    changes: list[Change] = []

    def push(op: ChangeOp, section: ChangeSection, **kwargs: Any) -> None:
        changes.append(make_change(len(changes) + 1, op, section, **kwargs))

    # Competencies first, so questions in the same reply can refer to new ones.
    order = {
        ChangeSection.ROLE: 0,
        ChangeSection.COMPETENCIES: 1,
        ChangeSection.QUESTIONS: 2,
        ChangeSection.SCREENING: 3,
        ChangeSection.SETTINGS: 4,
    }
    new_comps: dict[str, dict[str, Any]] = {}
    for change in sorted(ai.changes, key=lambda c: order[c.section]):
        section, op, reason = change.section, change.op, _clip(change.reason, 300) or None
        target = (
            asm.current_item(section, change.target_id)
            if section
            in (ChangeSection.COMPETENCIES, ChangeSection.QUESTIONS, ChangeSection.SCREENING)
            else None
        )

        if op is AiChatOp.REMOVE:
            if section in (ChangeSection.ROLE, ChangeSection.SETTINGS) or target is None:
                asm.notes.append(f"Skipped removing “{change.target_id}”: it isn't in the plan.")
                continue
            push(ChangeOp.REMOVE, section, target_id=change.target_id, before=target, reason=reason)
            continue

        if section is ChangeSection.ROLE:
            _role_change(asm, change, cur, push, reason)
            continue
        if section is ChangeSection.SETTINGS:
            _settings_change(change, cur, push, reason)
            continue
        if op is AiChatOp.REPLACE and target is None:
            asm.notes.append(f"Skipped changing “{change.target_id}”: it isn't in the plan.")
            continue

        if section is ChangeSection.COMPETENCIES:
            if change.competency is None:
                continue
            pick = change.competency
            if op is AiChatOp.REPLACE:
                assert change.target_id is not None
                if pick.existing_id is None and pick.library_id is None and pick.custom is None:
                    pick = pick.model_copy(update={"existing_id": change.target_id})
                if pick.existing_id is not None:
                    pick = pick.model_copy(update={"existing_id": change.target_id})
                taken = comp_ids - {change.target_id}
                for sid in _signal_ids(target):
                    asm.used_signals.discard(sid)
                item = asm.competency(pick, taken_ids=taken)
                if item is None:
                    continue
                if pick.library_id is not None and item["id"] != change.target_id:
                    # Swapping in a different library competency: remove, then add.
                    push(
                        ChangeOp.REMOVE,
                        section,
                        target_id=change.target_id,
                        before=target,
                        reason=reason,
                    )
                    new_comps[item["id"]] = item
                    push(ChangeOp.ADD, section, target_id=item["id"], after=item, reason=reason)
                    continue
                if item["id"] != change.target_id and pick.custom is not None:
                    item["id"] = change.target_id  # a replacement keeps the item's id
                    asm.comp_map[pick.custom.id] = change.target_id
                push(
                    ChangeOp.REPLACE,
                    section,
                    target_id=change.target_id,
                    before=target,
                    after=item,
                    reason=reason,
                )
            else:
                if pick.existing_id is not None:
                    continue
                item = asm.competency(pick, taken_ids=comp_ids)
                if item is None:
                    asm.notes.append("Skipped adding a competency that is already in the plan.")
                    continue
                new_comps[item["id"]] = item
                push(ChangeOp.ADD, section, target_id=item["id"], after=item, reason=reason)
            continue

        if section is ChangeSection.QUESTIONS:
            if change.question is None:
                continue
            plan_comps = {
                c["id"]: c
                for c in (cur.get("competencies") or [])
                if isinstance(c, dict) and isinstance(c.get("id"), str)
            } | new_comps
            pick_q = change.question
            if op is AiChatOp.REPLACE:
                assert change.target_id is not None
                if (
                    pick_q.existing_id is None
                    and pick_q.library_id is None
                    and pick_q.custom is None
                ):
                    pick_q = pick_q.model_copy(update={"existing_id": change.target_id})
                if pick_q.existing_id is not None:
                    pick_q = pick_q.model_copy(update={"existing_id": change.target_id})
                taken = flow_ids - {change.target_id}
                item = asm.question(pick_q, plan_comps=plan_comps, taken_ids=taken)
                if item is None:
                    continue
                item["id"] = change.target_id
                push(
                    ChangeOp.REPLACE,
                    section,
                    target_id=change.target_id,
                    before=target,
                    after=item,
                    reason=reason,
                )
            else:
                if pick_q.existing_id is not None:
                    continue
                item = asm.question(pick_q, plan_comps=plan_comps, taken_ids=flow_ids)
                if item is None:
                    continue
                push(ChangeOp.ADD, section, target_id=item["id"], after=item, reason=reason)
            continue

        if section is ChangeSection.SCREENING:
            if op is AiChatOp.REPLACE or change.screening_id is None:
                asm.notes.append(
                    "Screening questions can be added or removed, not reworded, by the assistant."
                )
                continue
            item = asm.screening(change.screening_id, taken_ids=flow_ids)
            if item is None:
                continue
            push(ChangeOp.ADD, section, target_id=item["id"], after=item, reason=reason)

    return changes, asm.notes


def _role_change(
    asm: Assembler, change: AiChatChange, cur: dict[str, Any], push: Any, reason: str | None
) -> None:
    edit = change.role
    if edit is None:
        return
    role = as_dict(cur.get("role"))
    after: dict[str, Any] = {}
    if edit.title and edit.title.strip() and edit.title.strip() != role.get("title"):
        after["title"] = _clip(edit.title, 120)
    if edit.duration_min is not None:
        minutes = min(45, max(10, edit.duration_min))
        if minutes != role.get("duration_min"):
            after["duration_min"] = minutes
    new_band: LevelBand | None = None
    if edit.level is not None and edit.level.value != role.get("level"):
        try:
            family = RoleFamily(str(role.get("family")))
        except ValueError:
            family = None
        if family is not None and edit.level not in FAMILY_LEVELS[family]:
            asm.notes.append(
                f"Skipped level “{edit.level.value}”: it doesn't belong to this role family."
            )
        else:
            after["level"] = edit.level.value
            new_band = LEVEL_BAND[edit.level]
    if not after:
        return
    push(
        ChangeOp.REPLACE,
        ChangeSection.ROLE,
        before={k: role.get(k) for k in after},
        after=after,
        reason=reason,
    )

    # A new level band needs that band's rubric anchors on library competencies.
    if new_band is not None and new_band is not asm.band:
        for comp in as_list(cur.get("competencies")):
            if not isinstance(comp, dict) or not comp.get("library_ref"):
                continue
            lc = asm.library.competencies.get(str(comp.get("id")))
            if lc is None or new_band not in lc.anchors:
                continue
            new_anchors = lc.anchors[new_band].model_dump(mode="json")
            if comp.get("anchors") == new_anchors:
                continue
            item = copy.deepcopy(comp)
            item["anchors"] = new_anchors
            push(
                ChangeOp.REPLACE,
                ChangeSection.COMPETENCIES,
                target_id=comp["id"],
                before=comp,
                after=item,
                reason=f"Library rubric for the {new_band.value} level band.",
            )


def _settings_change(
    change: AiChatChange, cur: dict[str, Any], push: Any, reason: str | None
) -> None:
    edit = change.settings
    if edit is None:
        return
    current = as_dict(cur.get("settings"))
    after: dict[str, Any] = {}
    for key, value in edit.model_dump().items():
        if value is None:
            continue
        if key == "max_probes":
            value = min(3, max(0, int(value)))
        if current.get(key) != value:
            after[key] = value
    if after:
        push(
            ChangeOp.REPLACE,
            ChangeSection.SETTINGS,
            before={k: current.get(k) for k in after},
            after=after,
            reason=reason,
        )
