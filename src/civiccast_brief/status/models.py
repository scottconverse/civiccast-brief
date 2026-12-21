"""Shared names and small value types for the status dashboard."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

#: The eight live Colorado cities, in the order the page shows them.
CITIES: Final[tuple[str, ...]] = (
    "boulder",
    "erie",
    "lafayette",
    "longmont",
    "louisville",
    "lyons",
    "nederland",
    "superior",
)

CITY_NAMES: Final[dict[str, str]] = {
    "boulder": "Boulder",
    "erie": "Erie",
    "lafayette": "Lafayette",
    "longmont": "Longmont",
    "louisville": "Louisville",
    "lyons": "Lyons",
    "nederland": "Nederland",
    "superior": "Superior",
}

#: Windows Task Scheduler names the dashboard reads.  The city names match CITIES.
WEEKLY_TASK_PREFIX: Final = "CivicCast Brief weekly"
DESK_TASK: Final = "CivicCast Brief desk"
BACKUP_TASK: Final = "CivicCast Brief backup"
STATUS_TASK: Final = "CivicCast Brief status"

#: Task Scheduler result codes that are not failures.
TASK_RUNNING: Final = 0x41301
TASK_ALREADY_RUNNING: Final = 0x800710E0
TASK_NEVER_RUN: Final = 0x41303


def city_name(slug: str) -> str:
    """The display name for a city slug."""
    return CITY_NAMES.get(slug, slug.replace("-", " ").title())


def city_folder_name(slug: str) -> str:
    """The production working-folder name for a city (Longmont's is weekly-real)."""
    return "weekly-real" if slug == "longmont" else f"weekly-{slug}"


@dataclass(frozen=True)
class Problem:
    """One current problem, ranked before it is shown in the Problems panel."""

    severity: str
    priority: int
    message: str
    source: str
    city: str = ""
    reason: str = ""
    evidence: str = ""
    log: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "severity": self.severity,
            "priority": self.priority,
            "message": self.message,
            "source": self.source,
            "city": self.city,
            "reason": self.reason,
            "evidence": self.evidence,
            "log": self.log,
        }
