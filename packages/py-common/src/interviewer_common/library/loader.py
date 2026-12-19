"""Loads the starter library (YAML package data) and builds plans from templates."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from importlib import resources
from importlib.resources.abc import Traversable
from typing import Any

import yaml
from pydantic import TypeAdapter

from interviewer_common.library.models import (
    LibraryCompetency,
    LibraryQuestion,
    LibraryScreening,
    LibraryTemplate,
)
from interviewer_common.plan.models import (
    LEVEL_BAND,
    Competency,
    InterviewPlan,
    Question,
    QuestionSource,
    Role,
    ScreeningQuestion,
)


class LibraryError(Exception):
    """The library content is inconsistent (a bug in the YAML, caught by tests and CI)."""


@dataclass(frozen=True)
class Library:
    competencies: dict[str, LibraryCompetency]
    questions: dict[str, LibraryQuestion]
    screening: dict[str, LibraryScreening]
    templates: dict[str, LibraryTemplate]

    def questions_for(self, competency_id: str) -> list[LibraryQuestion]:
        return [q for q in self.questions.values() if q.competency_ids[0] == competency_id]


def _data_dir() -> Traversable:
    return resources.files("interviewer_common.library").joinpath("data")


def _read_yaml_lists(folder: Traversable) -> list[Any]:
    items: list[Any] = []
    for entry in sorted(folder.iterdir(), key=lambda e: e.name):
        if entry.name.endswith((".yaml", ".yml")):
            loaded = yaml.safe_load(entry.read_text(encoding="utf-8")) or []
            if not isinstance(loaded, list):
                raise LibraryError(f"{entry.name}: expected a list at the top level")
            items.extend(loaded)
    return items


def _index[T: (LibraryCompetency, LibraryQuestion, LibraryScreening, LibraryTemplate)](
    items: list[T], kind: str
) -> dict[str, T]:
    out: dict[str, T] = {}
    for item in items:
        if item.id in out:
            raise LibraryError(f"duplicate {kind} id '{item.id}'")
        out[item.id] = item
    return out


@cache
def load_library() -> Library:
    data = _data_dir()
    comps = TypeAdapter(list[LibraryCompetency]).validate_python(
        _read_yaml_lists(data.joinpath("competencies"))
    )
    questions = TypeAdapter(list[LibraryQuestion]).validate_python(
        _read_yaml_lists(data.joinpath("questions"))
    )
    screening = TypeAdapter(list[LibraryScreening]).validate_python(
        yaml.safe_load(data.joinpath("screening.yaml").read_text(encoding="utf-8"))
    )
    templates = TypeAdapter(list[LibraryTemplate]).validate_python(
        yaml.safe_load(data.joinpath("templates.yaml").read_text(encoding="utf-8"))
    )
    library = Library(
        competencies=_index(comps, "competency"),
        questions=_index(questions, "question"),
        screening=_index(screening, "screening"),
        templates=_index(templates, "template"),
    )
    _check_integrity(library)
    return library


def _check_integrity(lib: Library) -> None:
    """Reference checks that Pydantic can't do on single items."""
    signal_owner: dict[str, str] = {}
    for comp in lib.competencies.values():
        for sig in comp.signals:
            if sig.id in signal_owner:
                raise LibraryError(
                    f"signal '{sig.id}' used by both '{signal_owner[sig.id]}' and '{comp.id}'"
                )
            signal_owner[sig.id] = comp.id

    for q in lib.questions.values():
        for cid in q.competency_ids:
            if cid not in lib.competencies:
                raise LibraryError(f"question '{q.id}' references unknown competency '{cid}'")
        for band in q.bands:
            primary = lib.competencies[q.competency_ids[0]]
            if band not in primary.anchors:
                raise LibraryError(
                    f"question '{q.id}' targets band '{band}' but competency "
                    f"'{primary.id}' has no anchors for it"
                )
        for signal_id in q.expected_signals:
            if signal_owner.get(signal_id) not in q.competency_ids:
                raise LibraryError(f"question '{q.id}' expects foreign signal '{signal_id}'")

    for t in lib.templates.values():
        for tc in t.competencies:
            if tc.ref not in lib.competencies:
                raise LibraryError(f"template '{t.id}' references unknown competency '{tc.ref}'")
        for tq in t.questions:
            if tq.ref not in lib.questions:
                raise LibraryError(f"template '{t.id}' references unknown question '{tq.ref}'")
        for sid in t.screening:
            if sid not in lib.screening:
                raise LibraryError(f"template '{t.id}' references unknown screening '{sid}'")


def build_plan_from_template(
    template_id: str,
    *,
    duration_min: int | None = None,
    library: Library | None = None,
) -> InterviewPlan:
    """Turn a library template into a full, editable Interview Plan.

    Anchors are taken from the band that matches the template's level.
    The result is *not* validated here: call ``validate_plan`` on it.
    """
    lib = library or load_library()
    try:
        template = lib.templates[template_id]
    except KeyError as exc:
        raise LibraryError(f"unknown template '{template_id}'") from exc
    band = LEVEL_BAND[template.level]

    competencies: list[Competency] = []
    for tc in template.competencies:
        lc = lib.competencies[tc.ref]
        if band not in lc.anchors:
            raise LibraryError(f"competency '{lc.id}' has no anchors for band '{band}'")
        competencies.append(
            Competency(
                id=lc.id,
                library_ref=lc.ref,
                name=lc.name,
                definition=lc.definition,
                weight=tc.weight,
                must_pass=tc.must_pass,
                job_relatedness=tc.job_relatedness,
                signals=lc.signals,
                anchors=lc.anchors[band],
                insufficient_evidence=lc.insufficient_evidence,
                language_skill=lc.language_skill,
            )
        )

    questions = [
        Question(
            id=lq.id,
            library_ref=lq.ref,
            competency_ids=lq.competency_ids,
            type=lq.type,
            source=QuestionSource.LIBRARY,
            text=lq.text,
            variants=lq.variants,
            must_cover=tq.must_cover,
            time_alloc_s=tq.time_alloc_s or lq.default_time_alloc_s,
            difficulty=lq.difficulty,
            probes=lq.probes,
            expected_signals=lq.expected_signals,
        )
        for tq in template.questions
        for lq in [lib.questions[tq.ref]]
    ]

    screening = [
        ScreeningQuestion(
            id=ls.id,
            library_ref=ls.ref,
            text=ls.text,
            answer_type=ls.answer_type,
            options=ls.options,
            flag_if=ls.flag_if,
        )
        for sid in template.screening
        for ls in [lib.screening[sid]]
    ]

    return InterviewPlan(
        role=Role(
            title=template.title,
            family=template.family,
            level=template.level,
            duration_min=duration_min or template.duration_min,
        ),
        competencies=competencies,
        questions=questions,
        screening=screening,
    )
