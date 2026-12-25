"""Where each city's website goes: nothing, a folder on this PC, or Cloudflare.

``site.json`` sits next to the desk's ``desk.db`` (the city's work folder), not in the city
folder, because it belongs to the desk's job::

    {
      "target": "none"
    }

    {
      "target": "folder",
      "base_url": "https://longmont.example.org",
      "media_base_url": "https://longmont.example.org/media",
      "out": "C:/web/longmont",
      "media_out": "C:/web/longmont/media"
    }

    {
      "target": "cloudflare",
      "base_url": "https://longmont.civiccastbrief.org",
      "media_base_url": "https://media.civiccastbrief.org/longmont",
      "project": "civiccast-brief-longmont",
      "bucket": "civiccast-brief-media",
      "prefix": "longmont/",
      "account": ""
    }

The setup wizard's Website step fills ``{slug}`` in one set of patterns for every city and
writes each city's own resolved ``site.json``. The desk builds its Station with the publish
steps this module makes: the site is rebuilt from what is published, then put where readers
get it. A missing file means no website; a broken one means no website and a warning, as
``weekly.json`` is handled.

Paths inside this module, exactly: the city's work folder is ``db.parent`` (the hub's
``DIR/<slug>/``, which holds ``desk.db``, ``city/`` and ``runs/weekly/``; a single-city desk's
``--db`` folder). The site builds into ``<db.parent>/site/episodes``, ``site/media`` and
``site/out``; a live city's, into its weekly run's ``live`` folder.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from pathlib import Path, PureWindowsPath
from typing import Any, Final
from urllib.parse import urlparse

SETTINGS_NAME: Final = "site.json"
TARGETS: Final = ("none", "folder", "cloudflare")
PROJECT_RE: Final = re.compile(r"^[a-z0-9-]{1,58}$")
BUCKET_RE: Final = re.compile(r"^[a-z0-9-]{3,63}$")
#: The Windows Credential Manager target the deploy step reads (``station/deploy.py``).
TOKEN_CREDENTIAL: Final = "CivicCastBrief/cloudflare-deploy"


@dataclass(frozen=True)
class SiteSettings:
    """One city's website choice and the values that choice needs."""

    target: str = "none"
    base_url: str = ""
    media_base_url: str = ""
    out: str = ""
    media_out: str = ""
    project: str = ""
    bucket: str = ""
    prefix: str = ""
    account: str = ""
    #: The voices a live city's weekly script asks for; empty means the city's voices.json.
    audio_engine: str = ""
    audio_fallback_engine: str = ""

    #: A live city's weekly script. Only the computer whose Task Scheduler runs it may update the
    #: site (review/live_tasks.py). Found by ``for_city``, never saved in ``site.json``.
    live_script: str = ""

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        del data["live_script"]
        return data


DEFAULT: Final = SiteSettings()


def _text(data: Mapping[str, Any], key: str) -> str:
    value = data.get(key, "")
    return "" if value is None else str(value).strip()


def load(path: str | Path) -> tuple[SiteSettings, str]:
    """``site.json`` and, when it is broken, a warning; a missing file means no website."""
    path = Path(path)
    if not path.exists():
        return DEFAULT, ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return DEFAULT, f"{path} could not be read: {exc}. Saving the form replaces it."
    if not isinstance(data, dict):
        return DEFAULT, f"{path} must hold a JSON object. Saving the form replaces it."
    target = _text(data, "target") or "none"
    if target not in TARGETS:
        return DEFAULT, (
            f"{path} has the unknown website choice {target!r}. Saving the form replaces it."
        )
    settings = SiteSettings(
        target=target,
        base_url=_text(data, "base_url"),
        media_base_url=_text(data, "media_base_url"),
        out=_text(data, "out"),
        media_out=_text(data, "media_out"),
        project=_text(data, "project"),
        bucket=_text(data, "bucket"),
        prefix=_text(data, "prefix"),
        account=_text(data, "account"),
        audio_engine=_text(data, "audio_engine"),
        audio_fallback_engine=_text(data, "audio_fallback_engine"),
    )
    return settings, ""


def save(path: str | Path, settings: SiteSettings) -> Path:
    """Write ``site.json`` through a temporary file, so a crash never leaves half a file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(settings.to_json(), indent=2, ensure_ascii=False) + "\n"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)
    return path


def _is_full_path(text: str) -> bool:
    """True for a full path on this OS or a full Windows path, so C:\\ paths pass on Linux too."""
    return Path(text).is_absolute() or PureWindowsPath(text).is_absolute()


def _http_url(text: str) -> bool:
    parsed = urlparse(text)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def validate(settings: SiteSettings) -> list[tuple[str, str]]:
    """Every setting that will not work, as (field, plain message); empty when it is usable."""
    errors: list[tuple[str, str]] = []
    if settings.target not in TARGETS:
        return [("target", "Choose None, a folder on this PC, or Cloudflare.")]
    if settings.target == "none":
        return errors
    if not _http_url(settings.base_url):
        errors.append(("base_url", "The site address must start with http:// or https://."))
    if not _http_url(settings.media_base_url):
        errors.append(("media_base_url", "The media address must start with http:// or https://."))
    if settings.target == "folder":
        if not settings.out.strip():
            errors.append(("out", "Write the web root folder, like C:\\web\\longmont."))
        elif not _is_full_path(settings.out):
            errors.append(("out", "The web root must be a full path, like C:\\web\\longmont."))
        if not settings.media_out.strip():
            errors.append(("media_out", "Write the media folder, like C:\\web\\longmont\\media."))
        elif not _is_full_path(settings.media_out):
            errors.append(
                (
                    "media_out",
                    "The media folder must be a full path, like C:\\web\\longmont\\media.",
                )
            )
    else:
        if not PROJECT_RE.match(settings.project):
            errors.append(
                (
                    "project",
                    "The Pages project needs 1 to 58 lowercase letters, digits or hyphens.",
                )
            )
        if not BUCKET_RE.match(settings.bucket):
            errors.append(
                (
                    "bucket",
                    "The R2 bucket needs 3 to 63 lowercase letters, digits or hyphens.",
                )
            )
        if not settings.prefix.strip():
            errors.append(("prefix", "Write the key prefix in the bucket, like longmont/."))
    return errors


def resolve(values: Mapping[str, Any], slug: str) -> SiteSettings:
    """One city's settings from the wizard's patterns, with ``{slug}`` filled in."""

    def filled(key: str) -> str:
        return _text(values, key).replace("{slug}", slug)

    return SiteSettings(
        target=_text(values, "target") or "none",
        base_url=filled("base_url"),
        media_base_url=filled("media_base_url"),
        out=filled("out"),
        media_out=filled("media_out"),
        project=filled("project"),
        bucket=filled("bucket"),
        prefix=filled("prefix"),
        account=filled("account"),
    )


def city_slug(city_dir: str | Path) -> str:
    """The city's slug: ``city.json``'s when it has one, else its folder's name."""
    city_dir = Path(city_dir)
    try:
        data = json.loads((city_dir / "city.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if isinstance(data, dict):
        slug = str(data.get("slug") or "").strip()
        if slug:
            return slug
    return city_dir.parent.name if city_dir.name == "city" else city_dir.name


def for_city(db: str | Path, city_dir: str | Path) -> tuple[SiteSettings, str]:
    """A city's website settings and, when they cannot be used, a warning.

    ``site.json`` wins. A live city that has none is deployed by its own weekly script
    (a copy of ops/weekly-city.ps1 in the city's folder), so its settings are read from there.
    Either way a folder with such a script reaches Cloudflare only where that script is scheduled:
    a copy of the folder may hold a ``site.json`` too."""
    path = Path(db).parent / SETTINGS_NAME
    city = Path(city_dir).name
    try:
        if not path.exists():
            return _from_script(path.parent, city)
        settings, warning = load(path)
        if settings.target == "cloudflare" and (script := _weekly_script(path.parent, city)):
            settings = replace(settings, live_script=str(script))
        return settings, warning
    except (OSError, ValueError) as exc:
        return DEFAULT, f"{exc}. The desk does not update this city's website."


def _weekly_script(folder: Path, city: str) -> Path | None:
    folder = Path(os.path.abspath(folder))  # as a scheduled task names it
    named = folder / f"weekly-{city}.ps1"
    scripts = [named] if named.is_file() else sorted(folder.glob("weekly-*.ps1"))
    if not scripts:
        return None
    if len(scripts) > 1:
        names = ", ".join(script.name for script in scripts)
        raise ValueError(f"{folder} has more than one weekly script ({names})")
    return scripts[0]


def _from_script(folder: Path, city: str) -> tuple[SiteSettings, str]:
    script = _weekly_script(folder, city)
    if script is None:
        return DEFAULT, ""
    text = script.read_text(encoding="utf-8-sig", errors="replace").replace("$City", city)

    def variable(name: str) -> str:
        found = re.search(rf"(?m)^\s*\${name}\s*=\s*['\"]([^'\"]*)['\"]", text)
        return found[1] if found else ""

    def option(name: str) -> str:
        # Written on the command line, or as one word of a PowerShell list.
        found = re.search(rf"(?<![\w-])--{name}['\"]?[\s,]+['\"]?([^\s'\",`]+)", text)
        return found[1] if found else ""

    settings = SiteSettings(
        target="cloudflare",
        base_url=option("base-url"),
        media_base_url=option("media-base-url"),
        project=variable("Project"),
        bucket=variable("Bucket"),
        prefix=variable("Prefix"),
        account=variable("env:CLOUDFLARE_ACCOUNT_ID"),
        audio_engine=option("audio-engine"),
        audio_fallback_engine=option("audio-fallback-engine"),
        live_script=str(script),
    )
    problems = [message for _, message in validate(settings)]
    if settings.prefix != f"{city}/":
        # Media is removed under this prefix, so it must be this city's own.
        problems.append(f"The media prefix is {settings.prefix!r}, not {city}/.")
    if problems:
        raise ValueError(f"{script} cannot be used: {' '.join(problems).rstrip('.')}")
    return settings, ""


def build_folders(db: str | Path) -> tuple[Path, Path, Path]:
    """The site build's episodes, media and out folders, all under the work folder.

    A live city's weekly run builds into ``live``, and the desk must build the same site."""
    live = Path(db).parent / "live"
    if (live / "episodes").is_dir():
        return live / "episodes", live / "media", live / "site"
    site = Path(db).parent / "site"
    return site / "episodes", site / "media", site / "out"


def publish_steps(
    settings: SiteSettings,
    city_dir: str | Path,
    db: str | Path,
    weekly_work: str | Path,
    voices: str | Path | None = None,
) -> list[list[str]]:
    """The command that builds the site from the desk and puts it where readers get it.

    Empty for None. It is one command (station/live.py), so one lock covers the build and the
    deploy. The site build copies ``city.json`` into the episodes folder itself, so nothing else
    has to be there.
    """
    if settings.target == "none":
        return []
    episodes, media, out = build_folders(db)
    step = [
        sys.executable,
        "-m",
        "civiccast_brief.station",
        "publish",
        settings.target,
        "--city",
        str(city_dir),
        "--work",
        str(weekly_work),
        "--db",
        str(db),
        "--episodes",
        str(episodes),
        "--media",
        str(media),
        "--site-out",
        str(out),
        "--base-url",
        settings.base_url,
        "--media-base-url",
        settings.media_base_url,
    ]
    voice_file = Path(voices) if voices is not None else Path(city_dir) / "voices.json"
    if settings.audio_engine:
        step += ["--audio-engine", settings.audio_engine]
        if settings.audio_fallback_engine:
            step += ["--audio-fallback-engine", settings.audio_fallback_engine]
    elif voice_file.is_file():
        step += ["--voices", str(voice_file)]
    if settings.target == "folder":
        return [[*step, "--out", settings.out, "--media-out", settings.media_out]]
    step += ["--project", settings.project, "--bucket", settings.bucket]
    step += ["--prefix", settings.prefix]
    if settings.account:
        step += ["--account", settings.account]
    if settings.live_script:
        step += ["--live-script", settings.live_script]
    return [step]


# ----- the wizard's Check Cloudflare ---------------------------------------------------------


def credential_exists() -> bool:
    """True when the deploy token is in Windows Credential Manager. The value is never kept."""
    try:
        from civiccast_brief.record.credentials import read_windows_credential

        return bool(read_windows_credential(TOKEN_CREDENTIAL))
    except Exception:  # noqa: BLE001 - a missing store or platform just means "not found"
        return False


def npx_present() -> bool:
    """True when npx is on PATH, which the Cloudflare deploy runs wrangler through."""
    return shutil.which("npx") is not None
