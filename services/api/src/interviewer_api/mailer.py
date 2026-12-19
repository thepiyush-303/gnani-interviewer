"""Outgoing email (decisions.md Q15, T3).

Until an email provider (Resend or Amazon SES) is chosen, every email is written
to the ``email_outbox`` table and the terminal. In development the outbox *is*
the delivery: the website's /dev/outbox page shows it. Outside development the
outbox page doesn't exist, so magic links can't be read there, and logging in by
email waits for a real provider.
"""

from __future__ import annotations

import logging
from typing import Literal

from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from interviewer_api.models import EmailOutbox
from interviewer_api.settings import ApiSettings

log = logging.getLogger("interviewer_api.mailer")

EmailKind = Literal["magic_link", "team_invite"]


async def send_email(
    session: AsyncSession,
    settings: ApiSettings,
    *,
    to: str,
    subject: str,
    body: str,
    kind: EmailKind,
) -> None:
    """Queue an email in the current transaction (it is 'sent' only if that commits)."""
    await session.execute(
        insert(EmailOutbox).values(to_email=to, subject=subject, body_text=body, kind=kind)
    )
    if settings.demo_enabled:
        # The body holds a working link: print it only on a developer's machine.
        log.warning("DEV EMAIL to %s | %s\n%s", to, subject, body)
    else:
        log.info("email queued: kind=%s", kind)


def magic_link_email(link: str) -> tuple[str, str]:
    return (
        "Your sign-in link",
        "Click the link below to sign in to Interviewer. It works once and expires in "
        f"15 minutes.\n\n{link}\n\nIf you didn't ask for this, you can ignore this email.",
    )


def team_invite_email(*, org_name: str, inviter: str, role: str, link: str) -> tuple[str, str]:
    role_label = role.replace("_", " ")
    return (
        f"You're invited to join {org_name} on Interviewer",
        f"{inviter} invited you to join {org_name} as a {role_label}.\n\n"
        f"Accept the invitation (valid for 7 days):\n{link}",
    )
