"""The Website settings: site.json, its checks, and the publish commands it makes."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from civiccast_brief.review import site_settings
from civiccast_brief.review.site_settings import SiteSettings


def folder_settings(**changes) -> SiteSettings:
    values = {
        "target": "folder",
        "base_url": "https://longmont.example.org",
        "media_base_url": "https://longmont.example.org/media",
        "out": "C:/web/longmont",
        "media_out": "C:/web/longmont/media",
    }
    values.update(changes)
    return SiteSettings(**values)


def cloudflare_settings(**changes) -> SiteSettings:
    values = {
        "target": "cloudflare",
        "base_url": "https://longmont.civiccastbrief.org",
        "media_base_url": "https://media.civiccastbrief.org/longmont",
        "project": "civiccast-brief-longmont",
        "bucket": "civiccast-brief-media",
        "prefix": "longmont/",
    }
    values.update(changes)
    return SiteSettings(**values)


def paths(tmp_path):
    db = tmp_path / "alpha" / "desk.db"
    city_dir = tmp_path / "alpha" / "city"
    weekly_work = tmp_path / "alpha" / "runs" / "weekly"
    return city_dir, db, weekly_work


# ----- site.json -----------------------------------------------------------------------------


def test_a_missing_file_means_no_website(tmp_path):
    settings, warning = site_settings.load(tmp_path / "site.json")
    assert settings.target == "none"
    assert warning == ""


def test_a_broken_file_means_no_website_and_a_warning(tmp_path):
    path = tmp_path / "site.json"
    path.write_text("{not json", encoding="utf-8")
    settings, warning = site_settings.load(path)
    assert settings.target == "none"
    assert str(path) in warning and "could not be read" in warning


def test_an_unknown_choice_means_no_website_and_a_warning(tmp_path):
    path = tmp_path / "site.json"
    path.write_text(json.dumps({"target": "ftp"}), encoding="utf-8")
    settings, warning = site_settings.load(path)
    assert settings.target == "none"
    assert "unknown website choice" in warning


def test_save_writes_through_a_temporary_file_and_load_reads_it_back(tmp_path):
    path = tmp_path / "site.json"
    saved = site_settings.save(path, cloudflare_settings(account="abc123"))
    assert saved == path
    assert not (tmp_path / "site.json.tmp").exists()
    settings, warning = site_settings.load(path)
    assert warning == ""
    assert settings == cloudflare_settings(account="abc123")


# ----- validate ------------------------------------------------------------------------------


def test_none_is_always_valid_and_needs_nothing():
    assert site_settings.validate(SiteSettings(target="none")) == []


def test_a_good_folder_passes():
    assert site_settings.validate(folder_settings()) == []


def test_a_folder_needs_http_addresses_and_full_paths():
    errors = dict(
        site_settings.validate(
            folder_settings(
                base_url="longmont.example.org", media_base_url="", out="web", media_out=""
            )
        )
    )
    assert set(errors) == {"base_url", "media_base_url", "out", "media_out"}
    assert "http:// or https://" in errors["base_url"]
    assert "full path" in errors["out"]


def test_a_windows_path_counts_as_full_on_every_os():
    assert site_settings._is_full_path("C:\\web\\longmont") is True
    assert site_settings._is_full_path("web") is False


def test_cloudflare_checks_the_project_bucket_and_prefix():
    assert site_settings.validate(cloudflare_settings()) == []
    errors = dict(
        site_settings.validate(
            cloudflare_settings(project="CivicCast_Brief", bucket="ab", prefix="")
        )
    )
    assert set(errors) == {"project", "bucket", "prefix"}
    assert "58" in errors["project"]
    assert "63" in errors["bucket"]


def test_an_unknown_target_is_refused():
    errors = dict(site_settings.validate(SiteSettings(target="ftp")))
    assert "target" in errors


def test_resolve_fills_the_slug_everywhere():
    values = {
        "target": "cloudflare",
        "base_url": "https://{slug}.civiccastbrief.org",
        "media_base_url": "https://media.civiccastbrief.org/{slug}",
        "project": "civiccast-brief-{slug}",
        "bucket": "media",
        "prefix": "{slug}/",
        "account": "",
    }
    settings = site_settings.resolve(values, "longmont")
    assert settings.base_url == "https://longmont.civiccastbrief.org"
    assert settings.media_base_url == "https://media.civiccastbrief.org/longmont"
    assert settings.project == "civiccast-brief-longmont"
    assert settings.prefix == "longmont/"


# ----- publish_steps -------------------------------------------------------------------------


def test_none_makes_no_publish_steps(tmp_path):
    city_dir, db, weekly_work = paths(tmp_path)
    assert site_settings.publish_steps(SiteSettings(), city_dir, db, weekly_work) == []


def test_a_folder_site_is_built_and_deployed_by_one_command(tmp_path):
    """One command, so one lock covers the build and the deploy (station/live.py)."""
    city_dir, db, weekly_work = paths(tmp_path)
    [step] = site_settings.publish_steps(folder_settings(), city_dir, db, weekly_work)
    site = db.parent / "site"
    assert step == [
        sys.executable,
        "-m",
        "civiccast_brief.station",
        "publish",
        "folder",
        "--city",
        str(city_dir),
        "--work",
        str(weekly_work),
        "--db",
        str(db),
        "--episodes",
        str(site / "episodes"),
        "--media",
        str(site / "media"),
        "--site-out",
        str(site / "out"),
        "--base-url",
        "https://longmont.example.org",
        "--media-base-url",
        "https://longmont.example.org/media",
        "--out",
        "C:/web/longmont",
        "--media-out",
        "C:/web/longmont/media",
    ]


def test_folder_adds_the_city_voices_when_it_has_them(tmp_path):
    city_dir, db, weekly_work = paths(tmp_path)
    city_dir.mkdir(parents=True)
    (city_dir / "voices.json").write_text("{}", encoding="utf-8")
    [step] = site_settings.publish_steps(folder_settings(), city_dir, db, weekly_work)
    assert step[step.index("--voices") + 1] == str(city_dir / "voices.json")


def test_a_cloudflare_site_names_its_project_bucket_and_prefix(tmp_path):
    city_dir, db, weekly_work = paths(tmp_path)
    [step] = site_settings.publish_steps(cloudflare_settings(), city_dir, db, weekly_work)
    assert step[4] == "cloudflare"
    assert step[-6:] == [
        "--project",
        "civiccast-brief-longmont",
        "--bucket",
        "civiccast-brief-media",
        "--prefix",
        "longmont/",
    ]


def test_cloudflare_adds_the_account_when_it_is_given(tmp_path):
    city_dir, db, weekly_work = paths(tmp_path)
    [step] = site_settings.publish_steps(
        cloudflare_settings(account="abc123"), city_dir, db, weekly_work
    )
    assert step[-2:] == ["--account", "abc123"]


def test_an_explicit_voices_file_is_used_when_present(tmp_path):
    city_dir, db, weekly_work = paths(tmp_path)
    voices = tmp_path / "elsewhere.json"
    voices.write_text("{}", encoding="utf-8")
    [step] = site_settings.publish_steps(
        folder_settings(), city_dir, db, weekly_work, voices=voices
    )
    assert step[step.index("--voices") + 1] == str(voices)


def test_the_publish_command_reads_every_option_it_is_given(tmp_path, monkeypatch):
    """The desk writes this command and station/app.py reads it: neither may drift."""
    from civiccast_brief.station import app

    city_dir, db, weekly_work = paths(tmp_path)
    for settings in (
        folder_settings(),
        cloudflare_settings(account="a", audio_engine="gemini", audio_fallback_engine="lfm3"),
    ):
        [step] = site_settings.publish_steps(settings, city_dir, db, weekly_work)
        args = app.build_parser().parse_args(step[3:])
        assert (args.command, args.target, args.db) == ("publish", settings.target, db)


# ----- a live city: its settings are in its own weekly script ----------------------------------

INSTALLED = """
$Here = $PSScriptRoot
$Bucket = 'civiccast-brief-media'
$Prefix = 'longmont/'
$Project = 'civiccast-brief-longmont'
& $Python -m civiccast_brief.weekly run --city cities\\longmont --db desk.db --days 14 `
    --episodes live\\episodes --media live\\media --site-out $site `
    --base-url https://longmont.civiccastbrief.org --media-base-url https://media.civiccastbrief.org/longmont --audio-engine gemini --audio-fallback-engine lfm3 --diarize `
    *>&1
$env:CLOUDFLARE_ACCOUNT_ID = '0123456789abcdef0123456789abcdef'
"""
FROM_SCRIPT = {"audio_engine": "gemini", "audio_fallback_engine": "lfm3"}


def live_city(tmp_path, script: str, name: str = "weekly-longmont.ps1"):
    folder = tmp_path / "weekly-real"
    city_dir = folder / "cities" / "longmont"
    city_dir.mkdir(parents=True)
    (folder / "live" / "episodes").mkdir(parents=True)
    if script:
        (folder / name).write_text(script, encoding="utf-8")
    return folder / "desk.db", city_dir


def test_a_live_city_s_settings_are_read_from_its_installed_script(tmp_path):
    db, city_dir = live_city(tmp_path, INSTALLED)
    settings, warning = site_settings.for_city(db, city_dir)
    assert warning == ""
    assert settings == cloudflare_settings(
        account="0123456789abcdef0123456789abcdef",
        live_script=str(db.parent / "weekly-longmont.ps1"),
        **FROM_SCRIPT,
    )


def test_a_copy_of_the_repo_s_own_script_reads_the_same(tmp_path):
    """ops/weekly-city.ps1 takes the city as a parameter; the city folder's name fills it in."""
    script = Path(__file__).resolve().parents[2] / "ops" / "weekly-city.ps1"
    db, city_dir = live_city(tmp_path, script.read_text(encoding="utf-8"), "weekly-city.ps1")
    settings, warning = site_settings.for_city(db, city_dir)
    assert warning == ""
    assert settings == cloudflare_settings(
        live_script=str(db.parent / "weekly-city.ps1"), **FROM_SCRIPT
    )


def test_a_live_city_builds_into_the_folders_its_weekly_run_uses(tmp_path):
    db, city_dir = live_city(tmp_path, INSTALLED)
    (city_dir / "voices.json").write_text("{}", encoding="utf-8")
    settings, _ = site_settings.for_city(db, city_dir)
    [step] = site_settings.publish_steps(settings, city_dir, db, db.parent / "runs" / "weekly")
    live = db.parent / "live"
    assert step[step.index("--episodes") + 1] == str(live / "episodes")
    assert step[step.index("--media") + 1] == str(live / "media")
    assert step[step.index("--site-out") + 1] == str(live / "site")
    assert step[step.index("--audio-engine") + 1] == "gemini"
    assert step[step.index("--audio-fallback-engine") + 1] == "lfm3"
    assert "--voices" not in step  # the script does not pass them, so the sound stays the same


def test_a_live_city_s_command_names_the_script_that_must_be_scheduled(tmp_path):
    db, city_dir = live_city(tmp_path, INSTALLED)
    settings, _ = site_settings.for_city(db, city_dir)
    [step] = site_settings.publish_steps(settings, city_dir, db, db.parent / "runs" / "weekly")
    assert step[step.index("--live-script") + 1] == str(db.parent / "weekly-longmont.ps1")


def test_a_copied_site_json_does_not_get_round_the_script_check(tmp_path):
    db, city_dir = live_city(tmp_path, INSTALLED)
    path = site_settings.save(db.with_name("site.json"), cloudflare_settings())
    settings, _ = site_settings.for_city(db, city_dir)
    script = str(db.parent / "weekly-longmont.ps1")
    assert settings == cloudflare_settings(live_script=script)
    site_settings.save(path, settings)
    assert "live_script" not in path.read_text(encoding="utf-8")  # each folder finds its own


def test_site_json_wins_over_the_script(tmp_path):
    db, city_dir = live_city(tmp_path, INSTALLED)
    site_settings.save(db.with_name("site.json"), SiteSettings(target="none"))
    assert site_settings.for_city(db, city_dir) == (SiteSettings(), "")


def test_a_script_for_another_city_or_a_missing_setting_is_refused_with_a_warning(tmp_path):
    for number, (script, said) in enumerate(
        [
            (INSTALLED.replace("$Prefix = 'longmont/'", "$Prefix = 'boulder/'"), "prefix"),
            (INSTALLED.replace("$Project = 'civiccast-brief-longmont'", ""), "Pages project"),
        ]
    ):
        db, city_dir = live_city(tmp_path / str(number), script)
        settings, warning = site_settings.for_city(db, city_dir)
        assert settings.target == "none"
        assert said in warning and "weekly-longmont.ps1" in warning


def test_a_city_with_no_script_and_no_site_json_has_no_website(tmp_path):
    db, city_dir = live_city(tmp_path, "")
    assert site_settings.for_city(db, city_dir) == (SiteSettings(), "")


def test_two_scripts_that_could_be_the_city_s_are_not_guessed_between(tmp_path):
    db, city_dir = live_city(tmp_path, INSTALLED, "weekly-a.ps1")
    db.with_name("weekly-b.ps1").write_text(INSTALLED, encoding="utf-8")
    settings, warning = site_settings.for_city(db, city_dir)
    assert settings.target == "none"
    assert "weekly-a.ps1" in warning and "weekly-b.ps1" in warning


def test_city_slug_reads_city_json_then_the_folder_name(tmp_path):
    city_dir = tmp_path / "longmont-folder" / "city"
    city_dir.mkdir(parents=True)
    assert site_settings.city_slug(city_dir) == "longmont-folder"
    (city_dir / "city.json").write_text(json.dumps({"slug": "longmont"}), encoding="utf-8")
    assert site_settings.city_slug(city_dir) == "longmont"
