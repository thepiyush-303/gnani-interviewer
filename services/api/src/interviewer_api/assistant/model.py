"""Calling the model: Claude, or saved sample replies (decisions.md D20, D22).

``PlanModel`` is the one interface the runs use, so tests and ``AI_MODE=fake``
swap in a model that sends no request.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import ValidationError

from interviewer_common.assistant.ai_output import (
    AiChatReply,
    AiDraft,
    structured_output_schema,
)
from interviewer_common.assistant.changes import as_dict
from interviewer_common.assistant.jd_check import check_jd
from interviewer_common.assistant.library_draft import library_draft
from interviewer_common.plan.models import (
    FAMILY_LEVELS,
    LEVEL_BAND,
    LevelBand,
    QuestionType,
    RoleFamily,
    RoleLevel,
)

FALLBACK_BETA = "server-side-fallback-2026-07-01"
FAKE_MODEL_NAME = "sample-replies (test mode)"

OnStage = Callable[[str], Awaitable[None]]


@dataclass
class ModelCall:
    kind: str
    """``draft`` or ``chat``."""
    system: list[dict[str, Any]]
    user: str
    output: type[AiDraft] | type[AiChatReply]
    effort: str
    max_tokens: int
    stages: list[tuple[str, str]]
    """(JSON key, label): when the key shows up in the streamed reply, show the label."""
    first_stage: str
    context: dict[str, Any] = field(default_factory=dict)
    """Plain facts about the request (role, current plan, message) for the sample model."""


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


@dataclass
class ModelReply:
    parsed: AiDraft | AiChatReply
    model_served: str
    usage: Usage
    request_id: str | None = None


class ModelError(Exception):
    """A call that produced no usable reply. ``code`` and ``message`` are shown to the user."""

    status = "failed"

    def __init__(self, code: str, message: str, usage: Usage | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.usage = usage or Usage()


class ModelRefused(ModelError):
    status = "refused"


class PlanModel(Protocol):
    name: str

    async def run(self, call: ModelCall, on_stage: OnStage) -> ModelReply: ...


def parse_reply(call: ModelCall, text: str, usage: Usage) -> AiDraft | AiChatReply:
    try:
        return call.output.model_validate_json(text)
    except ValidationError as exc:
        raise ModelError(
            "bad_output",
            "The AI's reply wasn't in the expected format. Try again.",
            usage,
        ) from exc


class ClaudeModel:
    """Claude Opus 5.5 with adaptive thinking, structured output and the refusal fallback."""

    def __init__(self, model: str, api_key: str | None = None) -> None:
        self.name = model
        self._api_key = api_key
        self._client: Any = None

    def _get_client(self) -> Any:
        if self._client is None:
            import anthropic

            # Without an explicit key the SDK finds ANTHROPIC_API_KEY, then the
            # `ant auth login` profile on this machine.
            self._client = (
                anthropic.AsyncAnthropic(api_key=self._api_key)
                if self._api_key
                else anthropic.AsyncAnthropic()
            )
        return self._client

    async def run(self, call: ModelCall, on_stage: OnStage) -> ModelReply:
        import anthropic

        await on_stage(call.first_stage)
        schema = structured_output_schema(call.output)
        try:
            client = self._get_client()
            async with client.beta.messages.stream(
                model=self.name,
                max_tokens=call.max_tokens,
                system=call.system,
                messages=[{"role": "user", "content": call.user}],
                thinking={"type": "adaptive"},
                output_config={
                    "effort": call.effort,
                    "format": {"type": "json_schema", "schema": schema},
                },
                betas=[FALLBACK_BETA],
                fallbacks="default",
            ) as stream:
                pending = list(call.stages)
                async for event in stream:
                    if event.type == "text" and pending:
                        while pending and f'"{pending[0][0]}"' in event.snapshot:
                            _, label = pending.pop(0)
                            await on_stage(label)
                final = await stream.get_final_message()
                request_id = stream.request_id
        except anthropic.AuthenticationError as exc:
            raise ModelError(
                "ai_auth",
                "Claude refused the key or sign-in. Run `ant auth login` again, or check the key.",
            ) from exc
        except anthropic.PermissionDeniedError as exc:
            raise ModelError("ai_permission", f"Claude refused the request: {exc.message}") from exc
        except anthropic.RateLimitError as exc:
            raise ModelError(
                "ai_busy", "Claude is busy or the account's rate limit is reached. Try again soon."
            ) from exc
        except anthropic.BadRequestError as exc:
            raise ModelError(
                "ai_request_rejected", f"Claude rejected the request: {exc.message}"
            ) from exc
        except anthropic.APIStatusError as exc:
            raise ModelError(
                "ai_error", f"Claude returned an error ({exc.status_code}). Try again."
            ) from exc
        except anthropic.APIConnectionError as exc:
            raise ModelError(
                "ai_unreachable", "Claude can't be reached. Check the connection."
            ) from exc
        except anthropic.AnthropicError as exc:
            raise ModelError(
                "ai_not_configured",
                "No Claude key or sign-in found. Run `ant auth login`, or set ANTHROPIC_API_KEY.",
            ) from exc

        u = final.usage
        usage = Usage(
            input_tokens=u.input_tokens or 0,
            output_tokens=u.output_tokens or 0,
            cache_read_tokens=u.cache_read_input_tokens or 0,
            cache_write_tokens=u.cache_creation_input_tokens or 0,
        )
        # Check why it stopped before reading the content.
        if final.stop_reason == "refusal":
            category = getattr(final.stop_details, "category", None)
            raise ModelRefused(
                "refused",
                "The AI declined this request"
                + (f" ({category})" if category else "")
                + ". Try rewording it.",
                usage,
            )
        if final.stop_reason == "max_tokens":
            raise ModelError(
                "too_long",
                "The AI's answer was too long and got cut off. Try a smaller request.",
                usage,
            )
        text = "".join(block.text for block in final.content if block.type == "text")
        return ModelReply(
            parsed=parse_reply(call, text, usage),
            model_served=str(final.model),
            usage=usage,
            request_id=request_id,
        )


# ---------------------------------------------------------------- sample replies (AI_MODE=fake)


class FakeModel:
    """Sample replies built from the library, with no request sent.

    For trying the whole flow without a key (``AI_MODE=fake``, dev and test only).
    Each reply includes one custom question so the "AI draft" badge path shows.
    """

    name = FAKE_MODEL_NAME

    def __init__(self, delay_s: float = 0.4) -> None:
        self.delay_s = delay_s

    async def run(self, call: ModelCall, on_stage: OnStage) -> ModelReply:
        await on_stage(call.first_stage)
        for _, label in call.stages:
            await asyncio.sleep(self.delay_s)
            await on_stage(label)
        parsed = fake_draft(call.context) if call.kind == "draft" else fake_chat(call.context)
        return ModelReply(parsed=parsed, model_served=FAKE_MODEL_NAME, usage=Usage())


def fake_draft(context: dict[str, Any]) -> AiDraft:
    family = RoleFamily(context["family"])
    level = RoleLevel(context["level"])
    jd = str(context.get("job_description") or "")
    plan, _ = library_draft(
        family=family,
        level=level,
        duration_min=int(context["duration_min"]),
        title=str(context["title"]),
        job_description=jd,
    )
    first = plan.competencies[0]
    competencies = [
        {
            "existing_id": None,
            "library_id": c.id,
            "custom": None,
            "weight": c.weight,
            "must_pass": c.must_pass,
            "job_relatedness": c.job_relatedness,
        }
        for c in plan.competencies
    ]
    questions: list[dict[str, Any]] = [
        {
            "existing_id": None,
            "library_id": q.id,
            "custom": None,
            "competency_ids": q.competency_ids,
            "must_cover": q.must_cover,
            "time_alloc_s": q.time_alloc_s,
        }
        for q in plan.questions
    ]
    positive = [s.id for s in first.signals if "+" in s.id][:2]
    questions.append(
        {
            "existing_id": None,
            "library_id": None,
            "custom": {
                "id": f"{first.id}_sample_followup",
                "type": QuestionType.BEHAVIOURAL.value,
                "text": "Tell me about recent work you are proud of and your own part in it.",
                "variants": ["Describe a recent project you're proud of and what you did."],
                "probes": [{"type": "specificity", "text": "What did you do yourself?"}],
                "expected_signals": positive,
                "difficulty": 2,
                "adapted_from": None,
            },
            "competency_ids": [first.id],
            "must_cover": False,
            "time_alloc_s": 180,
        }
    )
    findings = check_jd(jd)
    return AiDraft.model_validate(
        {
            "jd_analysis": {
                "summary": "Sample analysis (test mode): no AI read this job description.",
                "responsibilities": [s for s in re.split(r"(?<=[.!?])\s+", jd) if s][:3],
                "must_have_skills": [],
                "nice_to_have_skills": [],
                "level_signals": [],
                "bias_findings": [
                    {"text": f.text, "why": f.why, "suggestion": f.suggestion} for f in findings[:2]
                ],
            },
            "competencies": competencies,
            "questions": questions,
            "screening_ids": [s.id for s in plan.screening],
            "notes": ["Sample reply (test mode): built from the library, not by AI."],
        }
    )


def fake_chat(context: dict[str, Any]) -> AiChatReply:
    message = str(context.get("message") or "")
    plan = as_dict(context.get("plan"))
    role = as_dict(plan.get("role"))
    base = {
        "target_id": None,
        "competency": None,
        "question": None,
        "screening_id": None,
        "role": None,
        "settings": None,
    }
    minutes = re.search(r"\b(\d{2})\s*(?:min|minutes)\b", message, re.IGNORECASE)
    changes: list[dict[str, Any]] = []
    if minutes:
        changes.append(
            {
                **base,
                "op": "replace",
                "section": "role",
                "role": {"title": None, "level": None, "duration_min": int(minutes.group(1))},
                "reason": "You asked for a different length.",
            }
        )
        reply = f"Sample reply (test mode): set the interview to {minutes.group(1)} minutes."
    elif "senior" in message.lower():
        try:
            family = RoleFamily(str(role.get("family")))
            levels = sorted(
                FAMILY_LEVELS[family], key=lambda lv: list(LevelBand).index(LEVEL_BAND[lv])
            )
        except ValueError:
            levels = []
        names = [lv.value for lv in levels]
        current = str(role.get("level"))
        position = names.index(current) if current in names else -1
        target = names[position + 1] if 0 <= position < len(names) - 1 else None
        if target:
            changes.append(
                {
                    **base,
                    "op": "replace",
                    "section": "role",
                    "role": {"title": None, "level": target, "duration_min": None},
                    "reason": "You asked for a more senior interview.",
                }
            )
        reply = "Sample reply (test mode): " + (
            f"moved the level to {target}." if target else "this role has no higher level."
        )
    else:
        comps = [c for c in plan.get("competencies") or [] if isinstance(c, dict) and c.get("id")]
        if comps:
            comp = comps[0]
            plus = [
                s["id"]
                for s in comp.get("signals") or []
                if isinstance(s, dict) and "+" in str(s.get("id"))
            ][:2]
            changes.append(
                {
                    **base,
                    "op": "add",
                    "section": "questions",
                    "question": {
                        "existing_id": None,
                        "library_id": None,
                        "custom": {
                            "id": f"{comp['id']}_sample_extra",
                            "type": "situational",
                            "text": "In your first week here, what would you do first, and why?",
                            "variants": [],
                            "probes": [{"type": "reasoning", "text": "Why that first?"}],
                            "expected_signals": plus,
                            "difficulty": 2,
                            "adapted_from": None,
                        },
                        "competency_ids": [comp["id"]],
                        "must_cover": False,
                        "time_alloc_s": 180,
                    },
                    "reason": "A sample extra question.",
                }
            )
        reply = "Sample reply (test mode): here is an extra optional question to look at."
    return AiChatReply.model_validate({"reply": reply, "changes": changes})
