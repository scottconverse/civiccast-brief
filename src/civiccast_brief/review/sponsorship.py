"""Publisher-owned, optional funding configuration and static public placements."""

from __future__ import annotations

import html
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

from civiccast_brief.review.store import ReviewError


def load(path: Path) -> dict:
    if not path.exists():
        return {"enabled": False, "contact": "", "placements": []}
    return json.loads(path.read_text(encoding="utf-8"))


def safe_url(value: str) -> str:
    value = value.strip()
    parsed = urlparse(value)
    if value and (parsed.scheme not in ("https", "http") or not parsed.netloc or parsed.username):
        raise ReviewError("Links must use a complete http or https address.")
    return value


def save(path: Path, data: dict) -> dict:
    clean = {
        "enabled": bool(data.get("enabled")),
        "contact": str(data.get("contact", "")).strip(),
        "placements": [],
    }
    for row in data.get("placements", []):
        name = str(row.get("name", "")).strip()
        if not name:
            continue
        item = {
            k: str(row.get(k, "")).strip()
            for k in ("name", "description", "price", "sponsor", "text", "starts_at", "ends_at")
        }
        item.update(
            url=safe_url(str(row.get("url", ""))),
            invoice_url=safe_url(str(row.get("invoice_url", ""))),
            approved=bool(row.get("approved")),
            site=bool(row.get("site")),
        )
        if item["approved"]:
            if item["site"] and (not item["sponsor"] or not item["url"]):
                raise ReviewError("Approved site placements need a sponsor name and website URL.")
            try:
                start, end = (datetime.fromisoformat(item[k]) for k in ("starts_at", "ends_at"))
                if not start.tzinfo or not end.tzinfo or end <= start:
                    raise ValueError
            except ValueError as exc:
                raise ReviewError(
                    "Approved placements need start and expiry with timezone; expiry must follow start."
                ) from exc
        clean["placements"].append(item)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(clean, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return clean


def export_public(out: Path, config: dict, *, now: datetime | None = None) -> None:
    """Write public rate card plus active, explicitly approved optional site placements."""
    folder = out / "sponsorship"
    folder.mkdir(parents=True, exist_ok=True)
    if not config.get("enabled"):
        (folder / "index.html").unlink(missing_ok=True)
        (folder / "placements.html").unlink(missing_ok=True)
        return
    esc = lambda value: html.escape(str(value), quote=True)
    rows = "".join(
        f"<li><h2>{esc(p['name'])}</h2><p>{esc(p['description'])}</p><p>{esc(p['price'])}</p></li>"
        for p in config.get("placements", [])
    )
    shell = '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>body{font:18px system-ui;max-width:42rem;margin:auto;padding:1rem;line-height:1.5}a{overflow-wrap:anywhere}</style><body>'
    (folder / "index.html").write_text(
        shell
        + f"<h1>Support this local publication</h1><p>Publisher-set rates. The local publisher owns the masthead, audience and revenue; no platform cut.</p><ul>{rows}</ul><p>Booking requests: {esc(config.get('contact', ''))}</p></body></html>",
        encoding="utf-8",
    )
    now = now or datetime.now(UTC)
    active = []
    for p in config.get("placements", []):
        if (
            p.get("site")
            and p.get("approved")
            and datetime.fromisoformat(p["starts_at"]) <= now < datetime.fromisoformat(p["ends_at"])
        ):
            active.append(
                f'<aside hidden data-sponsor-start="{esc(p["starts_at"])}" data-sponsor-end="{esc(p["ends_at"])}" aria-label="Sponsored placement"><h2>Sponsored by {esc(p["sponsor"])}</h2><p>{esc(p["text"])}</p><a href="{esc(p["url"])}">Sponsor website</a><p>Placement ends {esc(p["ends_at"])}</p></aside>'
            )
    (folder / "placements.html").write_text(
        shell
        + '<script src="../assets/sponsorship.js" defer></script><h1>Sponsored placements</h1>'
        + "".join(active)
        + "</body></html>",
        encoding="utf-8",
    )
