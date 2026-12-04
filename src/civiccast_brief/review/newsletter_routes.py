"""Authenticated editor flows for a publisher-curated weekly edition."""

from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path

from fastapi import Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse

from civiccast_brief.review import site_settings, sponsorship
from civiccast_brief.review.store import ReviewError


def add_routes(app, state, read_form, bad_token, *, source_dir=None, test_transport=None):
    # Import here so the desk keeps one source of newsletter behavior.
    from civiccast_brief.review.newsletter import NewsletterStore, catalog, render_issue

    editions = NewsletterStore(state.store.path)
    config_path = state.store.path.parent / "sponsorship.json"
    source = Path(source_dir) if source_dir else state.store.path.parent / "site" / "episodes"
    if not source_dir and not source.exists():
        for legacy in (
            state.store.path.parent / "live" / "episodes",
            state.store.path.parent / "site-in",
        ):
            if legacy.exists():
                source = legacy
                break

    def context():
        settings, _ = site_settings.load(state.store.path.parent / "site.json")
        base_url = settings.base_url
        items = catalog(source, base_url) if source.exists() else []
        return items, base_url

    def city_slug():
        if state.current:
            return state.current
        try:
            return json.loads((state.city_dir / "city.json").read_text(encoding="utf-8"))["slug"]
        except (OSError, TypeError, KeyError, ValueError):
            try:
                return json.loads((source / "city.json").read_text(encoding="utf-8"))["slug"]
            except (OSError, KeyError, ValueError):
                return "local"

    def page(issue=None, error="", notice="", status=200):
        try:
            items, base_url = context()
        except (ValueError, OSError) as exc:
            items, base_url, error = [], "", str(exc)
        selected = {item["id"]: n + 1 for n, item in enumerate((issue or {}).get("items", []))}
        return state.page(
            "newsletter.html",
            title="Weekly newsletter",
            nav="newsletter",
            status=status,
            issue=issue or {},
            editions=editions.list_issues(city=city_slug()),
            catalog=items,
            funding=sponsorship.load(config_path),
            error=error,
            notice=notice,
            base_url=base_url,
            source_dir=source,
            selected=selected,
        )

    @app.get("/newsletter", response_class=HTMLResponse)
    def index():
        return page()

    @app.get("/newsletter/issues/{issue_id}", response_class=HTMLResponse)
    def edit(issue_id: str):
        try:
            return page(editions.get(issue_id))
        except ReviewError:
            return PlainTextResponse("Edition not found", status_code=404)

    @app.post("/newsletter/save")
    async def save_issue(request: Request):
        form = await read_form(request)
        if form is None:
            return bad_token()
        try:
            items, base_url = context()
            selected = [
                (int(form.get("order_" + i["id"], "1")), n, i["id"])
                for n, i in enumerate(items)
                if form.get("choose_" + i["id"]) == "on"
            ]
            item_ids = [i[2] for i in sorted(selected)]
            sponsor = {
                k: form.get("sponsor_" + k, "")
                for k in ("name", "label", "text", "url", "starts_at", "ends_at", "invoice_url")
            }
            sponsor["approved"] = form.get("sponsor_approved") == "on"
            issue = editions.save_issue(
                city=city_slug(),
                masthead=form.get("masthead", ""),
                title=form.get("title", ""),
                intro=form.get("intro", ""),
                item_ids=item_ids,
                source_dir=source,
                base_url=base_url,
                funding_enabled=sponsorship.load(config_path).get("enabled", False),
                sponsor=sponsor if sponsor["name"] else None,
                issue_id=form.get("issue_id") or None,
            )
            return RedirectResponse("/newsletter/issues/" + str(issue["id"]), status_code=303)
        except (ReviewError, ValueError, OSError) as exc:
            return page(form, error=str(exc), status=400)

    @app.get("/newsletter/issues/{issue_id}/preview", response_class=HTMLResponse)
    def preview(issue_id: str):
        try:
            issue = editions.get(issue_id)
        except ReviewError:
            return PlainTextResponse("Edition not found", status_code=404)
        return HTMLResponse(render_issue(issue)["html"])

    @app.post("/newsletter/issues/{issue_id}/{action}")
    async def action(issue_id: str, action: str, request: Request):
        form = await read_form(request)
        if form is None:
            return bad_token()
        try:
            issue = editions.get(issue_id)
        except ReviewError:
            return PlainTextResponse("Edition not found", status_code=404)
        try:
            if action == "test":
                editions.send_test(issue_id, form.get("email", ""), transport=test_transport)
                notice = (
                    "Test sent to the controlled inbox. Check the actual message before scheduling."
                )
            elif action == "schedule":
                due = datetime.fromisoformat(form.get("due_at", ""))
                if not due.tzinfo:
                    due = due.astimezone()
                editions.schedule(issue_id, due.isoformat())
                notice = "Edition scheduled for confirmed newsletter subscribers only. Export makes its public issue page available immediately; delivery and the archive listing wait until the scheduled time. The delivery worker must be running."
            elif action == "export":
                out = state.store.path.parent / "newsletter-export"
                editions.export_archive(out, city=city_slug())
                sponsorship.export_public(out, sponsorship.load(config_path))
                assets = out / "assets"
                assets.mkdir(exist_ok=True)
                shutil.copyfile(
                    Path(__file__).parents[1] / "site" / "static" / "sponsorship.js",
                    assets / "sponsorship.js",
                )
                notice = f"Exported public archive and enabled funding pages to {out}. This isolated export does not deploy the site. Normal publishing includes editions directly from the desk database."
            else:
                return PlainTextResponse("Not found", status_code=404)
            return page(editions.get(issue_id), notice=notice)
        except (ReviewError, ValueError, OSError) as exc:
            return page(issue, error=str(exc), status=400)

    @app.post("/newsletter/funding")
    async def funding(request: Request):
        form = await read_form(request)
        if form is None:
            return bad_token()
        try:
            placement = {
                k: form.get(k, "")
                for k in (
                    "name",
                    "description",
                    "price",
                    "sponsor",
                    "text",
                    "url",
                    "invoice_url",
                    "starts_at",
                    "ends_at",
                )
            }
            placement.update(approved=form.get("approved") == "on", site=form.get("site") == "on")
            sponsorship.save(
                config_path,
                {
                    "enabled": form.get("enabled") == "on",
                    "contact": form.get("contact", ""),
                    "placements": [placement],
                },
            )
            return page(
                notice="Funding settings saved. Editorial issue content remains available with funding disabled."
            )
        except (ReviewError, ValueError, OSError) as exc:
            return page(error=str(exc), status=400)
