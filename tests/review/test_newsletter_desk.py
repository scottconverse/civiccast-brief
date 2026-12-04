"""Real authenticated editor forms, preview and controlled test transport."""

import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

from desk_signin import signed_in

from civiccast_brief.review import sponsorship
from civiccast_brief.review.newsletter import NewsletterStore
from civiccast_brief.review.store import ReviewStore
from civiccast_brief.review.web import make_desk_app
from civiccast_brief.site.build import build_site


def test_editor_assembles_previews_tests_schedules_and_disables_funding(tmp_path, monkeypatch):
    source = tmp_path / "site" / "episodes"
    shutil.copytree(Path(__file__).parents[1] / "site" / "fixtures" / "episodes", source)
    (tmp_path / "site.json").write_text(
        json.dumps({"target": "folder", "base_url": "https://example.org"})
    )
    monkeypatch.setenv("NEWSLETTER_TEST_TO", "editor@example.org")
    messages = []
    with ReviewStore(tmp_path / "desk.db") as store:
        client = signed_in(make_desk_app(store, newsletter_test_transport=messages.append))
        token = client.app.state.desk.token
        page = client.get("/newsletter")
        assert page.status_code == 200 and "Include " in page.text
        assert "2026-09-15-example-unapproved" not in page.text
        assert client.post("/newsletter/save", data={"token": "bad"}).status_code == 403
        now = datetime.now(UTC)
        data = {
            "token": token,
            "enabled": "on",
            "name": "Weekly sponsor",
            "description": "One labeled edition placement",
            "price": "$75 per edition",
            "contact": "publisher@example.org",
        }
        assert client.post("/newsletter/funding", data=data).status_code == 200
        issue_data = {
            "token": token,
            "masthead": "Our Local News",
            "title": "This week",
            "intro": "Welcome, neighbors.",
            "choose_2026-10-20-example-council": "on",
            "order_2026-10-20-example-council": "1",
            "sponsor_name": "Local Books",
            "sponsor_text": "Your independent bookstore",
            "sponsor_url": "https://books.example.org",
            "sponsor_invoice_url": "https://books.example.org/invoice/private",
            "sponsor_approved": "on",
            "sponsor_starts_at": (now - timedelta(days=1)).isoformat(),
            "sponsor_ends_at": (now + timedelta(days=5)).isoformat(),
        }
        saved = client.post("/newsletter/save", data=issue_data)
        assert saved.status_code == 200, saved.text
        assert 'href="https://books.example.org/invoice/private"' in saved.text
        assert "Open publisher invoice/payment link" in saved.text
        issue = NewsletterStore(store.path).list_issues()[0]
        preview = client.get(f"/newsletter/issues/{issue['id']}/preview")
        assert preview.status_code == 200 and "Welcome, neighbors." in preview.text
        assert "Paid sponsorship" in preview.text and "Local Books" in preview.text
        assert "/invoice/private" not in preview.text
        assert "viewport" in preview.text and "Evidence:" in preview.text
        sent = client.post(
            f"/newsletter/issues/{issue['id']}/test",
            data={"token": token, "email": "editor@example.org"},
        )
        assert sent.status_code == 200 and len(messages) == 1
        assert messages[0]["To"] == "editor@example.org"
        assert "Local Books" in messages[0].get_body(preferencelist=("html",)).get_content()
        scheduled = client.post(
            f"/newsletter/issues/{issue['id']}/schedule",
            data={"token": token, "due_at": (now + timedelta(days=1)).isoformat()},
        )
        assert scheduled.status_code == 200 and "Edition scheduled" in scheduled.text
        # A library creates the same editorial content with funding disabled.
        assert client.post("/newsletter/funding", data={"token": token}).status_code == 200
        library = client.post("/newsletter/save", data=issue_data)
        assert library.status_code == 200
        issues = NewsletterStore(store.path).list_issues()
        plain = next(i for i in issues if i["status"] == "draft")
        plain_preview = client.get(f"/newsletter/issues/{plain['id']}/preview").text
        assert "Local Books" not in plain_preview and "Paid sponsorship" not in plain_preview
        assert plain["items"] == issue["items"] and plain["intro"] == issue["intro"]
        assert client.get("/newsletter/issues/missing").status_code == 404


def test_optional_rate_card_site_placement_expiry_and_disabled_cleanup(tmp_path):
    now = datetime.now(UTC)
    path = tmp_path / "sponsorship.json"
    config = sponsorship.save(
        path,
        {
            "enabled": True,
            "contact": "news@example.org",
            "placements": [
                {
                    "name": "Homepage",
                    "description": "Labeled site placement",
                    "price": "$25/week",
                    "sponsor": "Library Friends",
                    "text": "Support local reading",
                    "url": "https://example.org",
                    "site": True,
                    "approved": True,
                    "starts_at": (now - timedelta(days=1)).isoformat(),
                    "ends_at": (now + timedelta(days=1)).isoformat(),
                }
            ],
        },
    )
    sponsorship.export_public(tmp_path, config, now=now)
    assert "$25/week" in (tmp_path / "sponsorship/index.html").read_text()
    assert "Sponsored by Library Friends" in (tmp_path / "sponsorship/placements.html").read_text()
    sponsorship.export_public(tmp_path, config, now=now + timedelta(days=2))
    assert "Library Friends" not in (tmp_path / "sponsorship/placements.html").read_text()
    sponsorship.export_public(tmp_path, {"enabled": False})
    assert not (tmp_path / "sponsorship/index.html").exists()


def test_local_newsletter_export_leaves_normal_site_output_buildable(tmp_path):
    source = tmp_path / "site" / "episodes"
    shutil.copytree(Path(__file__).parents[1] / "site" / "fixtures" / "episodes", source)
    (tmp_path / "site.json").write_text(
        json.dumps({"target": "folder", "base_url": "https://example.org"})
    )
    with ReviewStore(tmp_path / "desk.db") as store:
        client = signed_in(make_desk_app(store))
        token = client.app.state.desk.token
        saved = client.post(
            "/newsletter/save",
            data={
                "token": token,
                "masthead": "Local News",
                "title": "Weekly edition",
                "intro": "Our week",
                "choose_2026-10-20-example-council": "on",
                "order_2026-10-20-example-council": "1",
            },
        )
        assert saved.status_code == 200, saved.text
        issue = NewsletterStore(store.path).list_issues()[0]
        exported = client.post(f"/newsletter/issues/{issue['id']}/export", data={"token": token})
        assert exported.status_code == 200 and "newsletter-export" in exported.text
        assert (tmp_path / "newsletter-export/newsletter/index.html").exists()
        assert (tmp_path / "newsletter-export/assets/sponsorship.js").exists()
        assert (tmp_path / "newsletter-export/assets/archive.js").is_file()
        out = tmp_path / "site/out"
        assert not out.exists()  # The desk must not preempt normal site folder ownership.
        build_site(source, out, "https://example.org", publisher_db=store.path)
        assert (out / "index.html").is_file()
