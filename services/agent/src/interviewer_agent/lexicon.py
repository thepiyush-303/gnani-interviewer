"""How the AI says technical terms (Phase 4, idea.md CONV-10, decisions.md Q21).

Applied to the text sent to the voice only: captions and the transcript keep the
original wording. The list is short on purpose; add an entry when the voice gets a term
wrong. Plain Python, so it can be tested directly.
"""

from __future__ import annotations

import re

# (pattern, spoken form). Patterns are matched in order; most are case-sensitive, because
# "SQL" and "sql" in a sentence are the same term but "IT" and "it" are not.
_ENTRIES: tuple[tuple[str, str], ...] = (
    (r"(?<![\w.])k8s\b", "Kubernetes"),
    (r"(?<!\w)CI/CD(?!\w)", "C I C D"),
    (r"(?<!\w)C\+\+(?![\w+])", "C plus plus"),
    (r"(?<!\w)C#(?!\w)", "C sharp"),
    (r"(?<![\w.])\.NET\b", "dot net"),
    (r"(?<!\w)ASP\.NET\b", "A S P dot net"),
    (r"\bNode\.js\b", "Node J S"),
    (r"\bNext\.js\b", "Next J S"),
    (r"\bVue\.js\b", "Vue J S"),
    (r"\be\.g\.(?=\s|,|$)", "for example"),
    (r"\bi\.e\.(?=\s|,|$)", "that is"),
    (r"\betc\.(?=\s|,|$)", "et cetera"),
    (r"\bvs\.?(?=\s)", "versus"),
    (r"\s&\s", " and "),
)

_COMPILED = tuple((re.compile(pattern), spoken) for pattern, spoken in _ENTRIES)


def speakable(text: str) -> str:
    """The text as the voice should say it."""
    for pattern, spoken in _COMPILED:
        text = pattern.sub(spoken, text)
    return text
