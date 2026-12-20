"""Who can do what inside a company (decisions.md Q15: D5, D12).

The API enforces these on every request; the website only uses them to hide
buttons a person couldn't use anyway.
"""

from __future__ import annotations

from enum import StrEnum


class MemberRole(StrEnum):
    ADMIN = "admin"
    RECRUITER = "recruiter"
    HIRING_MANAGER = "hiring_manager"
    VIEWER = "viewer"


class Permission(StrEnum):
    INTERVIEWS_READ = "interviews.read"
    INTERVIEWS_WRITE = "interviews.write"
    """Create, edit, publish and close interviews."""
    TEAM_READ = "team.read"
    TEAM_MANAGE = "team.manage"
    """Invite people, change roles, remove members."""
    ORG_MANAGE = "org.manage"
    """Company name and settings."""
    AUDIT_READ = "audit.read"
    CANDIDATES_READ = "candidates.read"
    """See candidates, their links and statuses (decisions.md Q18)."""
    CANDIDATES_MANAGE = "candidates.manage"
    """Add candidates, withdraw links, answer requests and read their details (Q18)."""
    SESSIONS_CONTENT = "sessions.content"
    """Read interview transcripts and play recordings; each opening is audited (D56)."""


ROLE_PERMISSIONS: dict[MemberRole, frozenset[Permission]] = {
    MemberRole.ADMIN: frozenset(Permission),
    MemberRole.RECRUITER: frozenset(
        {
            Permission.INTERVIEWS_READ,
            Permission.INTERVIEWS_WRITE,
            Permission.TEAM_READ,
            Permission.CANDIDATES_READ,
            Permission.CANDIDATES_MANAGE,
            Permission.SESSIONS_CONTENT,
        }
    ),
    # Later also: approve plans and decide on candidates (D5).
    MemberRole.HIRING_MANAGER: frozenset(
        {
            Permission.INTERVIEWS_READ,
            Permission.TEAM_READ,
            Permission.CANDIDATES_READ,
            Permission.SESSIONS_CONTENT,
        }
    ),
    # Viewer/Auditor: read-only, including the audit log (D5, D12).
    MemberRole.VIEWER: frozenset(
        {
            Permission.INTERVIEWS_READ,
            Permission.TEAM_READ,
            Permission.AUDIT_READ,
            Permission.CANDIDATES_READ,
        }
    ),
}


def permissions_for(role: str) -> list[str]:
    return sorted(p.value for p in ROLE_PERMISSIONS[MemberRole(role)])
