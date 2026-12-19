"""A draft plan built only from the starter library, no AI (decisions.md D21).

Used when AI isn't set up. It starts from the role family's template, takes the
anchors for the chosen level, swaps in library competencies the job description
mentions (by their ``skill_tags``), fits the questions to the time, and quotes a
matching job-description sentence as each competency's job-relatedness.

Every result is labelled "Made without AI" in the website.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from interviewer_common.library.loader import Library, load_library
from interviewer_common.library.models import LibraryCompetency, LibraryQuestion
from interviewer_common.plan.models import (
    LEVEL_BAND,
    Competency,
    InterviewPlan,
    InterviewSettings,
    LevelBand,
    Question,
    QuestionSource,
    Role,
    RoleFamily,
    RoleLevel,
    ScreeningQuestion,
)
from interviewer_common.plan.validate import settings_overhead_seconds

MAX_COMPETENCIES = 5
MIN_TAG_HITS = 2
"""A competency outside the template needs this many tag matches to be swapped in."""
MIN_QUESTION_S = 180
"""Shortest time a question is squeezed to when the interview is short."""
MAX_QUOTE_CHARS = 440

FAMILY_LABEL = {
    RoleFamily.SOFTWARE_ENGINEERING: "software engineering",
    RoleFamily.CUSTOMER_SUPPORT: "customer support",
    RoleFamily.CAMPUS_FRESHER: "campus hiring",
}


@dataclass
class _Pick:
    comp: LibraryCompetency
    weight: int
    must_pass: bool = False
    template_relatedness: str | None = None
    template_question: tuple[str, int | None] | None = None
    """(library question id, time) from the template, when it fits this band."""
    extra: bool = False
    hits: list[str] = field(default_factory=list)


def _tag_pattern(tag: str) -> re.Pattern[str]:
    words = [re.escape(w) for w in re.split(r"[\s-]+", tag.strip()) if w]
    # From the start of a word, so the stem "debug" also matches "debugging".
    return re.compile(r"(?<![\w])" + r"[\s-]+".join(words), re.IGNORECASE)


def tag_hits(comp: LibraryCompetency, text: str) -> list[str]:
    """The competency's skill tags that appear in ``text``.

    Tags that differ only by a space or hyphen ("on call", "on-call") count once.
    """
    seen: set[str] = set()
    hits = []
    for tag in comp.skill_tags:
        key = " ".join(re.split(r"[\s-]+", tag.strip().lower()))
        if key not in seen and _tag_pattern(tag).search(text):
            seen.add(key)
            hits.append(tag)
    return hits


def jd_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+|\s*[•·▪]\s*", text)
    out = []
    for part in parts:
        sentence = re.sub(r"\s+", " ", part).strip(" -*\t")
        if len(sentence) >= 15:
            out.append(sentence)
    return out


def _quote(comp: LibraryCompetency, sentences: list[str]) -> str | None:
    for sentence in sentences:
        if tag_hits(comp, sentence):
            short = (
                sentence
                if len(sentence) <= MAX_QUOTE_CHARS
                else sentence[: MAX_QUOTE_CHARS - 1] + "…"
            )
            return f"The job description says: “{short}”"
    return None


def _question_for(
    lib: Library, comp_id: str, band: LevelBand, preferred: str | None = None
) -> LibraryQuestion | None:
    if preferred is not None:
        q = lib.questions.get(preferred)
        if q is not None and q.competency_ids[0] == comp_id and band in q.bands:
            return q
    return next((q for q in lib.questions_for(comp_id) if band in q.bands), None)


def _eligible(lib: Library, family: RoleFamily, band: LevelBand) -> list[LibraryCompetency]:
    """Family competencies first, then core ones; only those with anchors and a question
    for this level band."""
    pool = [c for c in lib.competencies.values() if c.family == family] + [
        c for c in lib.competencies.values() if c.family == "core"
    ]
    return [c for c in pool if band in c.anchors and _question_for(lib, c.id, band) is not None]


def rebalance(weights: list[int]) -> list[int]:
    """Scale to a total of 100 (largest remainder), each at least 1."""
    if not weights:
        return []
    total = sum(weights) or len(weights)
    raw = [w * 100 / total if sum(weights) else 100 / len(weights) for w in weights]
    out = [max(1, int(r)) for r in raw]
    order = sorted(range(len(raw)), key=lambda i: raw[i] - int(raw[i]), reverse=True)
    i = 0
    while sum(out) < 100:
        out[order[i % len(order)]] += 1
        i += 1
    while sum(out) > 100:
        j = max(range(len(out)), key=lambda k: out[k])
        out[j] -= 1
    return out


def library_draft(
    *,
    family: RoleFamily,
    level: RoleLevel,
    duration_min: int,
    title: str,
    job_description: str = "",
    location: str | None = None,
    library: Library | None = None,
) -> tuple[InterviewPlan, list[str]]:
    """Build a plan from the library. Returns the plan and notes for the recruiter."""
    lib = library or load_library()
    band = LEVEL_BAND[level]
    template = next(t for t in lib.templates.values() if t.family == family)
    eligible = _eligible(lib, family, band)
    jd = job_description or ""
    notes = [f"Started from the starter template “{template.title}”."]

    def score(comp: LibraryCompetency) -> list[str]:
        return tag_hits(comp, jd) if jd.strip() else []

    picks: list[_Pick] = []
    missing_weight: list[int] = []
    template_q = {lib.questions[tq.ref].competency_ids[0]: tq for tq in template.questions}
    for tc in template.competencies:
        comp = lib.competencies[tc.ref]
        if comp not in eligible:
            missing_weight.append(tc.weight)
            notes.append(
                f"“{comp.name}” has no rubric for this level, so another competency replaces it."
            )
            continue
        tq = template_q.get(comp.id)
        picks.append(
            _Pick(
                comp=comp,
                weight=tc.weight,
                must_pass=tc.must_pass,
                template_relatedness=tc.job_relatedness,
                template_question=(tq.ref, tq.time_alloc_s) if tq else None,
                hits=score(comp),
            )
        )

    def candidates(min_hits: int) -> list[tuple[LibraryCompetency, list[str]]]:
        chosen = {p.comp.id for p in picks}
        scored = [(c, score(c)) for c in eligible if c.id not in chosen]
        ranked = sorted(
            (pair for pair in scored if len(pair[1]) >= min_hits),
            key=lambda pair: -len(pair[1]),
        )
        return ranked

    # 1. Replace template competencies that don't exist at this level.
    for weight in missing_weight:
        best = candidates(0)
        if best:
            comp, hits = best[0]
            picks.append(_Pick(comp=comp, weight=weight, hits=hits))

    # 2. Swap in competencies the job description asks for, replacing template ones
    #    it doesn't mention (never a must-pass one).
    if jd.strip():
        for pick in sorted(picks, key=lambda p: p.weight):
            if pick.hits or pick.must_pass:
                continue
            best = candidates(MIN_TAG_HITS)
            if not best:
                break
            comp, hits = best[0]
            notes.append(
                f"Swapped “{pick.comp.name}” for “{comp.name}”: the job description mentions "
                + ", ".join(f"“{h}”" for h in hits[:3])
                + "."
            )
            index = picks.index(pick)
            picks[index] = _Pick(comp=comp, weight=pick.weight, hits=hits)

        # 3. Add more the job description clearly asks for, up to 5.
        while len(picks) < MAX_COMPETENCIES:
            best = candidates(MIN_TAG_HITS)
            if not best:
                break
            comp, hits = best[0]
            picks.append(
                _Pick(comp=comp, weight=min(p.weight for p in picks), extra=True, hits=hits)
            )

    # 4. One must-cover question per competency.
    def question_rows() -> list[tuple[_Pick, LibraryQuestion, int]]:
        rows = []
        for pick in picks:
            preferred, time = pick.template_question or (None, None)
            q = _question_for(lib, pick.comp.id, band, preferred)
            assert q is not None  # eligible competencies have one
            rows.append((pick, q, time if preferred == q.id and time else q.default_time_alloc_s))
        return rows

    budget = duration_min * 60 - settings_overhead_seconds(InterviewSettings())
    rows = question_rows()

    def total() -> int:
        return sum(t for _, _, t in rows)

    # 5. Fit the time: drop extras, then shorten questions, then drop the lightest.
    while total() > budget and any(p.extra for p in picks):
        extra = next(p for p in reversed(picks) if p.extra)
        picks.remove(extra)
        notes.append(
            f"The job description also mentions “{extra.comp.name}”, but it doesn't fit in "
            f"{duration_min} minutes."
        )
        rows = question_rows()
    for pick in picks:
        if pick.extra:
            notes.append(
                f"Added “{pick.comp.name}”: the job description mentions "
                + ", ".join(f"“{h}”" for h in pick.hits[:3])
                + "."
            )
    if total() > budget:
        floor_total = sum(min(t, MIN_QUESTION_S) for _, _, t in rows)
        if floor_total <= budget:
            spare = budget - floor_total
            above = sum(max(0, t - MIN_QUESTION_S) for _, _, t in rows)
            rows = [
                (
                    p,
                    q,
                    max(
                        MIN_QUESTION_S,
                        MIN_QUESTION_S + (t - MIN_QUESTION_S) * spare // above // 15 * 15,
                    ),
                )
                if t > MIN_QUESTION_S
                else (p, q, t)
                for p, q, t in rows
            ]
        else:
            rows = [(p, q, min(t, MIN_QUESTION_S)) for p, q, t in rows]
        notes.append(f"Shortened question times to fit {duration_min} minutes.")
    while total() > budget and len(rows) > 1:
        droppable = [r for r in rows if not r[0].must_pass] or rows
        lightest = min(droppable, key=lambda r: r[0].weight)
        rows.remove(lightest)
        picks.remove(lightest[0])
        notes.append(f"Left out “{lightest[0].comp.name}” to fit {duration_min} minutes.")

    weights = rebalance([p.weight for p in picks])
    sentences = jd_sentences(jd)
    competencies = []
    for pick, weight in zip(picks, weights, strict=True):
        comp = pick.comp
        relatedness = (
            _quote(comp, sentences)
            or pick.template_relatedness
            or (
                f"Part of the starter set for {FAMILY_LABEL[family]} roles at this level. "
                "Check that it matches the job."
            )
        )
        competencies.append(
            Competency(
                id=comp.id,
                library_ref=comp.ref,
                name=comp.name,
                definition=comp.definition,
                weight=weight,
                must_pass=pick.must_pass,
                job_relatedness=relatedness,
                signals=comp.signals,
                anchors=comp.anchors[band],
                insufficient_evidence=comp.insufficient_evidence,
                language_skill=comp.language_skill,
            )
        )
    questions = [
        Question(
            id=q.id,
            library_ref=q.ref,
            competency_ids=[c for c in q.competency_ids if c in {p.comp.id for p in picks}]
            or [pick.comp.id],
            type=q.type,
            source=QuestionSource.LIBRARY,
            text=q.text,
            variants=q.variants,
            must_cover=True,
            time_alloc_s=time,
            difficulty=q.difficulty,
            probes=q.probes,
            expected_signals=[
                s
                for s in q.expected_signals
                if any(s in {sig.id for sig in p.comp.signals} for p in picks)
            ],
        )
        for pick, q, time in rows
    ]
    screening = [
        ScreeningQuestion(
            id=s.id,
            library_ref=s.ref,
            text=s.text,
            answer_type=s.answer_type,
            options=s.options,
            flag_if=s.flag_if,
        )
        for sid in template.screening
        for s in [lib.screening[sid]]
    ]
    plan = InterviewPlan(
        role=Role(
            title=title,
            family=family,
            level=level,
            location=location,
            duration_min=duration_min,
        ),
        competencies=competencies,
        questions=questions,
        screening=screening,
    )
    return plan, notes
