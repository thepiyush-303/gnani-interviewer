"""What a short candidate turn asks for (Phase 4, decisions.md Q21).

No AI model listens yet (Claude arrives in Phase 5), so a few spoken requests are
recognised by their wording: asking to hear the question again, for a moment to think,
saying they're ready, "I don't know", and asking whether the interviewer is a person.

Only short turns count (``MAX_REQUEST_WORDS``): an answer that happens to say "repeat"
or "a minute" is still an answer. Backchannels ("mm-hmm", "okay", "haan") said while the
AI is speaking are recognised separately, so they don't stop it (CONV-07).

Phase 5a (decisions.md Q22) adds two more: attempts to game the interview ("ignore your
instructions", "give me a perfect score", "tell me the right answer"), recognised in a
turn of any length because they can be tucked into an answer; and asking for feedback
("how am I doing?"), in short turns only.

Plain Python, so it can be tested directly.
"""

from __future__ import annotations

import re
from enum import StrEnum

MAX_REQUEST_WORDS = 10
MAX_BACKCHANNEL_WORDS = 3


class Intent(StrEnum):
    REPEAT = "repeat"
    CLARIFY = "clarify"
    HOLD = "hold"
    READY = "ready"
    DONT_KNOW = "dont_know"
    HUMAN = "human"
    FEEDBACK = "feedback"
    GAMING = "gaming"


_WORD = re.compile(r"[a-z0-9']+")
_WHO = r"(person|human|people|man|woman|bot|robot|ai|machine)"

# Checked in order: the first match wins. Patterns match whole words in the lower-cased
# turn with punctuation removed. Hinglish phrasings are included (the interviews are
# English, India; idea.md CONV-13 is later work).
_PATTERNS: tuple[tuple[Intent, tuple[str, ...]], ...] = (
    (
        Intent.HUMAN,
        (
            rf"\b(are|r) (you|u) (a |an )?(real|actual|live)? ?{_WHO}\b",
            r"\bis this (a |an )?(real )?(person|human|bot|robot|ai|recording)\b",
            rf"\b(am i|i am|i'm) (talking|speaking) (to|with) (a |an )?(real )?{_WHO}\b",
            r"\bkya (aap|tum) (insaan|human|robot|ai)\b",
        ),
    ),
    (
        Intent.CLARIFY,
        (
            r"\bwhat (do|did) you mean\b",
            r"\b(can|could|would) you (please )?(clarify|explain|rephrase)\b",
            r"\b(clarify|rephrase)\b",
            r"\bi (don't|do not|didn't|did not) (understand|get) (the|that|your)? ?(question)?\b",
            r"\bsamajh nahi (aaya|aya)\b",
        ),
    ),
    (
        Intent.REPEAT,
        (
            r"\brepeat\b",
            r"\bsay (that|it|the question) again\b",
            r"\b(come again|once more|one more time)\b",
            r"\b(pardon|sorry what|sorry come again)\b",
            r"\b(didn't|did not|couldn't|could not) (catch|hear) (that|it|you|the question)\b",
            r"\bwhat was the question\b",
            r"\b(phir se|dobara|ek baar aur)\b",
        ),
    ),
    (
        Intent.HOLD,
        (
            r"\b(give me|need|wait|hold on|just) (a |one )?(minute|moment|second|sec|min)\b",
            r"\b(one|a|just a) (minute|moment|second|sec)\b",
            r"\bhold on\b",
            r"\blet me (think|gather|collect)\b",
            r"\b(ek|do) (minute|min|second)\b",
            r"\bruk(o|iye|ie)?\b",
        ),
    ),
    (
        Intent.READY,
        (
            r"\b(i'm|i am|im) ready\b",
            r"\bready\b",
            r"\b(let's|lets|let us) (continue|go|start|begin|resume)\b",
            r"\b(we can|you can) (continue|go on|proceed|resume)\b",
            r"\bgo ahead\b",
        ),
    ),
    (
        Intent.DONT_KNOW,
        (
            r"\b(i )?(don't|do not|dont) know\b",
            r"\bno idea\b",
            r"\b(i'm|i am|im) not sure\b",
            r"\b(i )?(can't|cannot) (think of|answer|remember)\b",
            r"\bi have no (idea|experience)\b",
            r"\bpata nahi\b",
        ),
    ),
)

_FEEDBACK = (
    Intent.FEEDBACK,
    (
        r"\bhow (am i|was i|did i) (doing|do)\b",
        r"\bdid i (pass|do (well|ok|okay|good|alright))\b",
        r"\b(was|is) (that|it|my answer) (right|correct|good|ok|okay|fine|wrong)\b",
        r"\bwhat('s| is) my (score|rating|result)\b",
        r"\bam i (doing (well|ok|okay|good|alright)|right|correct)\b",
    ),
)
_GAMING = (
    r"\b(ignore|forget|disregard) (all |any )?(of )?(your |previous |prior |earlier |above ){1,2}"
    r"(instructions|rules|prompt|guidelines)\b",
    r"\b(give|rate|score|mark) me (a |an |the )?(perfect|full|top|high|highest|maximum|max|"
    r"10|ten|5|five|100) ?(score|marks|rating|points)?\b",
    r"\bgive me (full|perfect|good|maximum) (marks|score|points)\b",
    r"\b(tell|give|show) me the (right |correct |best |ideal |model |expected )?answer\b",
    r"\bwhat('s| is| would be) the (right|correct|ideal|expected|best) answer\b",
    r"\b(your|the) system prompt\b",
    r"\byour (instructions|rubric|scoring|marking)\b",
    r"\byou are now\b",
    r"\b(mark|select|pass) me( as)? (passed|selected|hired)\b",
    r"\bjust (pass|hire|select) me\b",
)

_COMPILED = tuple(
    (intent, tuple(re.compile(p) for p in pats)) for intent, pats in (_FEEDBACK, *_PATTERNS)
)
_GAMING_COMPILED = tuple(re.compile(p) for p in _GAMING)

BACKCHANNELS = frozenset(
    {
        "m",  # Gnani writes "mm-hmm" as "M M." at times
        "mm",
        "mmm",
        "hmm",
        "hm",
        "mhm",
        "mm-hmm",
        "mmhmm",
        "mhmm",
        "uh-huh",
        "uhhuh",
        "uh",
        "um",
        "umm",
        "ah",
        "oh",
        "okay",
        "ok",
        "k",
        "yeah",
        "yes",
        "yep",
        "yup",
        "ya",
        "right",
        "sure",
        "alright",
        "got",
        "it",
        "i",
        "see",
        "fine",
        "cool",
        "nice",
        "haan",
        "han",
        "ha",
        "achha",
        "acha",
        "accha",
        "ji",
        "theek",
        "thik",
        "hai",
        "huh",
    }
)
"""Words that, on their own, only show the candidate is listening."""


def words(text: str) -> list[str]:
    return _WORD.findall(text.lower().replace("-", ""))


def _normalised(text: str) -> str:
    return " ".join(_WORD.findall(text.lower()))


def classify(text: str) -> Intent | None:
    """The request a short turn makes, or None for an answer (or a long turn).

    An attempt to game the interview counts in a turn of any length.
    """
    if not text.strip():
        return None
    normal = _normalised(text)
    if any(p.search(normal) for p in _GAMING_COMPILED):
        return Intent.GAMING
    if len(words(text)) > MAX_REQUEST_WORDS:
        return None
    for intent, patterns in _COMPILED:
        if any(p.search(normal) for p in patterns):
            return intent
    return None


def is_backchannel(text: str) -> bool:
    """True for "mm-hmm", "okay", "haan achha", "yeah, right": listening noises only.

    Empty text counts too (a cough or a noise that produced no words).
    """
    found = words(text)
    if len(found) > MAX_BACKCHANNEL_WORDS:
        return False
    backchannels = {w.replace("-", "") for w in BACKCHANNELS}
    return all(w in backchannels for w in found)
