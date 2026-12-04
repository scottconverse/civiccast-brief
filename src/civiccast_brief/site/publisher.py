"""Optional local publisher editions and placements during the normal site build."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from civiccast_brief.review import sponsorship
from civiccast_brief.site.model import City


@dataclass
class PublisherPages:
    db: Path | None = None
    newsletter: bool = False
    funding: dict[str, Any] = field(default_factory=dict)
    placements: list[dict[str, Any]] = field(default_factory=list)

    @property
    def context(self) -> dict[str, Any]:
        return {
            "publisher_newsletter": self.newsletter,
            "publisher_funding": bool(self.funding.get("enabled")),
            "publisher_placements": self.placements,
        }

    def export(self, out: Path, city: City, now: datetime) -> tuple[int, tuple]:
        excluded = ()
        if self.newsletter:
            from civiccast_brief.review.newsletter import NewsletterStore

            store = NewsletterStore(self.db)
            store.export_archive(out, city.slug, now=now, signup_url=city.signup_url or "")
            excluded = tuple(getattr(store, "export_excluded", ()))
        if self.funding.get("enabled"):
            sponsorship.export_public(out, self.funding, now=now)
        folders = [out / name for name in ("newsletter", "sponsorship")]
        count = sum(1 for folder in folders for path in folder.rglob("*") if path.is_file())
        return count, excluded


def load(db: Path | None, city: str, now: datetime) -> PublisherPages:
    """Nothing is added to a city until its publisher explicitly configures it."""
    if db is None or not db.is_file():
        return PublisherPages()
    newsletter = False
    with sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True) as conn:
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='newsletter_issues'"
        ).fetchone():
            newsletter = bool(
                conn.execute(
                    "SELECT 1 FROM newsletter_issues WHERE city=? LIMIT 1", (city,)
                ).fetchone()
            )
    funding = sponsorship.load(db.parent / "sponsorship.json")
    placements = []
    if funding.get("enabled"):
        for row in funding.get("placements", []):
            if not row.get("approved") or not row.get("site"):
                continue
            start, end = (datetime.fromisoformat(row[key]) for key in ("starts_at", "ends_at"))
            if start <= now < end:
                placements.append(row)
    return PublisherPages(db, newsletter, funding, placements)
