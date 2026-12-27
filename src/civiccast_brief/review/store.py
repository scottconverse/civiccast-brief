"""SQLite store for the editor desk.

One item is one piece of work for the site: an ``episode`` (meeting metadata, speaker labels
mapped to names, the recap and the two-host script) or an ``article`` (a JSON object: headline,
dek, sections of cited paragraphs, votes, quotes, topics).

States, as in TownReporter:

- ``review``: waiting for the editor. Every new, edited or redrafted item is here.
- ``held``: set aside; not published until the editor publishes it.
- ``killed``: will not run. Editing or redrafting it brings it back to review.
- ``published``: the editor (or auto-publish) published this exact content.

Publishing is for exact content. It records a SHA-256 hash of everything the export writes.
Any change to the content after that moves the item back to review and clears the publish
record, so the item must be published again before the export writes it.

Databases from the earlier producer screen (statuses draft, approved and rejected) are migrated
the first time the store opens them: draft becomes review, approved becomes published (keeping
its approval time and hash), rejected becomes killed.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final, Self

KINDS: Final = ("episode", "article")
STATUSES: Final = ("review", "held", "killed", "published")
UNKNOWN_SPEAKER: Final = "unknown"
SCHEMA_VERSION: Final = 2
PRODUCER_SCREEN: Final = "producer screen (approved before the desk)"
#: The ``published_by`` values the desk writes for a person's press: Publish, and Save on a
#: published item. Live databases also hold names that programs and repairs wrote.
EDITOR: Final = "editor"
EDITOR_EDITED: Final = "editor (edited)"
#: When a press is recorded for the public site: if readers saw the item or should now, or always
#: (an earlier press on it has not reached the site yet).
IF_PUBLIC: Final = "if public"
ALWAYS: Final = "always"
#: Old producer-screen status -> desk status.
MIGRATED_STATUS: Final = {"draft": "review", "approved": "published", "rejected": "killed"}

ITEMS_TABLE: Final = """
CREATE TABLE IF NOT EXISTS {name} (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL DEFAULT 'episode' CHECK (kind IN ('episode', 'article')),
    meeting_id TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    meeting_date TEXT NOT NULL,
    speakers TEXT NOT NULL DEFAULT '{{}}',
    recap TEXT NOT NULL DEFAULT '',
    script TEXT NOT NULL DEFAULT '',
    article TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'review'
        CHECK (status IN ('review', 'held', 'killed', 'published')),
    checks_passed INTEGER CHECK (checks_passed IN (0, 1)),
    checks_note TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    published_at TEXT,
    published_hash TEXT,
    published_by TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE (kind, meeting_id)
);
"""
OTHER_TABLES: Final = """
CREATE TABLE IF NOT EXISTS audio_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL REFERENCES items(id),
    requested_at TEXT NOT NULL,
    content_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL REFERENCES items(id),
    at TEXT NOT NULL,
    action TEXT NOT NULL,
    status TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS site_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL UNIQUE REFERENCES items(id),
    wanted TEXT NOT NULL CHECK (wanted IN ('on', 'off')),
    state TEXT NOT NULL CHECK (state IN ('waiting', 'updating', 'done', 'failed')),
    reason TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS story_evidence (
    content_hash TEXT PRIMARY KEY,
    evidence TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS script_story (
    item_id INTEGER PRIMARY KEY REFERENCES items(id),
    story_hash TEXT NOT NULL
);
"""


class ReviewError(Exception):
    """A desk operation was refused, or the database it needs is missing."""


def normalize_speakers(speakers: Mapping[str, str]) -> dict[str, str]:
    """Trim labels and names. A blank name becomes "unknown"; a blank label is an error."""
    clean: dict[str, str] = {}
    for label, name in speakers.items():
        key = " ".join(str(label).split())
        if not key:
            raise ReviewError("a speaker label cannot be blank")
        clean[key] = " ".join(str(name).split()) or UNKNOWN_SPEAKER
    return clean


REVIEW_ONLY_STAGE_NOTE = "Editor requested review.\n"


#: Starts the note of an item the system held because its story still failed its checks.
#: The desk reads a "system " note as an automatic hold.
DID_NOT_RUN = "system did not run: "


def is_untouched_automatic_stage(history: list[tuple[str, str]], kind: str = "article") -> bool:
    """A staged run may retry only while the desk has no editorial intervention. The
    system's own "did not run" hold is not one, nor is an episode's new script: the run itself
    replaces a failed one."""
    ours = ("staged", "rechecked", "redone") if kind == "episode" else ("staged", "rechecked")
    return any(action == "staged" for action, _ in history) and all(
        (action in ours and not note.startswith(REVIEW_ONLY_STAGE_NOTE))
        or (action == "held" and note.startswith(DID_NOT_RUN))
        for action, note in history
    )


def first_failure(checks_note: str) -> str:
    """The first failing check in a saved check report, on one line."""
    for line in checks_note.splitlines():
        if line.startswith("  ") and line.strip():
            return " ".join(line.split())
    return "it failed an automated check"


def _system_held(conn: sqlite3.Connection, item: DeskItem) -> bool:
    """Held, and the latest hold was the system's."""
    row = conn.execute(
        "SELECT note FROM history WHERE item_id = ? AND action = 'held' ORDER BY id DESC LIMIT 1",
        (item.id,),
    ).fetchone()
    return item.status == "held" and row is not None and row["note"].startswith(DID_NOT_RUN)


class TextChanged(ReviewError):
    """The item no longer has the text the person read."""


class StatusChanged(ReviewError):
    """The item no longer has the status the page showed, so a press would do something else."""


def _text(value: str) -> str:
    """Store text with Unix line endings. Browsers submit textareas with CRLF."""
    return str(value).replace("\r\n", "\n").replace("\r", "\n")


def normalize_article(article: Any) -> dict[str, Any]:
    """Check an article's shape and return a clean copy. Raises ReviewError naming the part.

    headline (text, required), dek (text), sections (list of {heading?, paragraphs: list of
    {text, cites: list of text}}), votes (list), quotes (list), topics (list of text).
    """
    if not isinstance(article, Mapping):
        raise ReviewError("an article must be a JSON object")
    headline = " ".join(str(article.get("headline") or "").split())
    if not headline:
        raise ReviewError("the article needs a headline")
    sections_in = article.get("sections") or []
    if not isinstance(sections_in, list) or not sections_in:
        raise ReviewError("the article needs at least one section")
    sections: list[dict[str, Any]] = []
    for s_no, section in enumerate(sections_in, start=1):
        if not isinstance(section, Mapping):
            raise ReviewError(f"section {s_no} must be an object")
        paragraphs_in = section.get("paragraphs") or []
        if not isinstance(paragraphs_in, list):
            raise ReviewError(f"section {s_no}: paragraphs must be a list")
        paragraphs: list[dict[str, Any]] = []
        for p_no, paragraph in enumerate(paragraphs_in, start=1):
            if not isinstance(paragraph, Mapping):
                raise ReviewError(f"section {s_no} paragraph {p_no} must be an object")
            text = _text(str(paragraph.get("text") or "")).strip()
            if not text:
                raise ReviewError(f"section {s_no} paragraph {p_no} has no text")
            cites = paragraph.get("cites") or []
            if not isinstance(cites, list):
                raise ReviewError(f"section {s_no} paragraph {p_no}: cites must be a list")
            paragraphs.append({**paragraph, "text": text, "cites": [str(c) for c in cites]})
        if not paragraphs:
            raise ReviewError(f"section {s_no} has no paragraphs")
        clean = {**section, "paragraphs": paragraphs}
        if "heading" in section:
            clean["heading"] = " ".join(str(section.get("heading") or "").split())
        sections.append(clean)
    for name in ("votes", "quotes", "topics"):
        if not isinstance(article.get(name) or [], list):
            raise ReviewError(f"the article's {name} must be a list")
    return {
        **article,
        "headline": headline,
        "dek": " ".join(str(article.get("dek") or "").split()),
        "sections": sections,
        "votes": list(article.get("votes") or []),
        "quotes": list(article.get("quotes") or []),
        "topics": [str(t) for t in article.get("topics") or []],
    }


def _canonical(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def published_by_person(published_by: str | None) -> bool:
    """True when a person pressed Publish or Save on the desk for this text."""
    return published_by in (EDITOR, EDITOR_EDITED)


def compute_content_hash(
    *,
    meeting_id: str,
    title: str,
    meeting_date: str,
    speakers: Mapping[str, str] | None = None,
    recap: str = "",
    script: str = "",
    kind: str = "episode",
    article: Mapping[str, Any] | None = None,
) -> str:
    """SHA-256 over the canonical JSON of everything the export writes.

    An episode's hash is the same as the earlier producer screen's, so migrated approvals still
    match their content.
    """
    if kind == "article":
        payload: dict[str, Any] = {
            "kind": "article",
            "meeting_id": meeting_id,
            "title": title,
            "meeting_date": meeting_date,
            "article": dict(article or {}),
        }
    else:
        payload = {
            "meeting_id": meeting_id,
            "title": title,
            "meeting_date": meeting_date,
            "speakers": dict(sorted((speakers or {}).items())),
            "recap": recap,
            "script": script,
        }
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class DeskItem:
    id: int
    kind: str
    meeting_id: str
    body: str
    title: str
    meeting_date: str
    speakers: dict[str, str]
    recap: str
    script: str
    article: dict[str, Any] | None
    status: str
    checks_passed: bool | None
    checks_note: str
    note: str
    published_at: str | None
    published_hash: str | None
    published_by: str | None
    updated_at: str

    @property
    def content_hash(self) -> str:
        return compute_content_hash(
            meeting_id=self.meeting_id,
            title=self.title,
            meeting_date=self.meeting_date,
            speakers=self.speakers,
            recap=self.recap,
            script=self.script,
            kind=self.kind,
            article=self.article,
        )

    @property
    def headline(self) -> str:
        return (self.article or {}).get("headline", "") if self.kind == "article" else self.title


#: The earlier name, kept for code that imports it.
ReviewItem = DeskItem


@dataclass(frozen=True)
class ContentUpdate:
    changed: bool
    previous_status: str
    status: str


@dataclass(frozen=True)
class AudioRequest:
    id: int
    item_id: int
    requested_at: str
    content_hash: str


@dataclass(frozen=True)
class SiteChange:
    """What the last press on an item asked of the public site, and how that went."""

    id: int
    item_id: int
    wanted: str
    state: str
    reason: str


@dataclass(frozen=True)
class HistoryEntry:
    at: str
    action: str
    status: str
    note: str


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _row_to_item(row: sqlite3.Row) -> DeskItem:
    checks = row["checks_passed"]
    return DeskItem(
        id=row["id"],
        kind=row["kind"],
        meeting_id=row["meeting_id"],
        body=row["body"],
        title=row["title"],
        meeting_date=row["meeting_date"],
        speakers=json.loads(row["speakers"] or "{}"),
        recap=row["recap"],
        script=row["script"],
        article=json.loads(row["article"]) if row["article"] else None,
        status=row["status"],
        checks_passed=None if checks is None else bool(checks),
        checks_note=row["checks_note"],
        note=row["note"],
        published_at=row["published_at"],
        published_hash=row["published_hash"],
        published_by=row["published_by"],
        updated_at=row["updated_at"],
    )


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _migrate_v1(conn: sqlite3.Connection) -> int:
    """Rebuild a producer-screen items table as a desk table. Returns the items moved."""
    conn.execute(ITEMS_TABLE.format(name="items_v2"))
    rows = conn.execute("SELECT * FROM items ORDER BY id").fetchall()
    for row in rows:
        old = row["status"]
        status = MIGRATED_STATUS.get(old)
        if status is None:
            raise ReviewError(f"item {row['id']} has an unknown status {old!r}; not migrated")
        published = status == "published"
        conn.execute(
            "INSERT INTO items_v2 (id, kind, meeting_id, body, title, meeting_date, speakers,"
            " recap, script, status, published_at, published_hash, published_by, updated_at)"
            " VALUES (?, 'episode', ?, '', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                row["id"],
                row["meeting_id"],
                row["title"],
                row["meeting_date"],
                row["speakers"],
                row["recap"],
                row["script"],
                status,
                row["approved_at"] if published else None,
                row["approved_hash"] if published else None,
                PRODUCER_SCREEN if published else None,
                row["updated_at"],
            ),
        )
    conn.execute("DROP TABLE items")
    conn.execute("ALTER TABLE items_v2 RENAME TO items")
    for table_sql in OTHER_TABLES.split(";"):
        if table_sql.strip():
            conn.execute(table_sql)
    now = _now()
    for row in rows:
        conn.execute(
            "INSERT INTO history (item_id, at, action, status, note) VALUES (?, ?, ?, ?, ?)",
            (
                row["id"],
                now,
                "migrated",
                MIGRATED_STATUS[row["status"]],
                f"was {row['status']} on the producer screen",
            ),
        )
    return len(rows)


class ReviewStore:
    """Desk items, their history and audio requests in one SQLite file.

    One connection is kept for the life of the store (close it, or use it as a context manager).
    Opening a WAL-mode database per call would cost about 0.3 s per save on Windows; one
    connection costs about 0.06 s. A lock serialises calls, so the desk's server threads and
    the caller can share the store.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self.migrated = 0
        self._conn = sqlite3.connect(
            self.path, isolation_level=None, timeout=10, check_same_thread=False
        )
        self._conn.row_factory = sqlite3.Row
        try:
            # WAL avoids creating and deleting a rollback journal on every save. With WAL,
            # synchronous=NORMAL only risks losing the last commits after a power cut; each save
            # and its status change commit together, so the database never holds a publish
            # record whose hash does not match its content.
            self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.execute("PRAGMA synchronous = NORMAL")
            self._open_schema()
        except BaseException:
            self._conn.close()
            raise

    def _open_schema(self) -> None:
        conn = self._conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            has_items = bool(
                conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'items'"
                ).fetchone()
            )
            if version > SCHEMA_VERSION:
                raise ReviewError(
                    f"{self.path} was made by a newer desk (schema {version}); update the program"
                )
            if has_items and "approved_hash" in _columns(conn, "items"):
                self.migrated = _migrate_v1(conn)
            else:
                conn.execute(ITEMS_TABLE.format(name="items"))
                for table_sql in OTHER_TABLES.split(";"):
                    if table_sql.strip():
                        conn.execute(table_sql)
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    @contextmanager
    def _connect(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._conn
            if not write:
                yield conn
                return
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")

    @staticmethod
    def _load(conn: sqlite3.Connection, item_id: int) -> DeskItem:
        row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        if row is None:
            raise ReviewError(f"no item with id {item_id}")
        return _row_to_item(row)

    @staticmethod
    def _log(conn: sqlite3.Connection, item_id: int, action: str, status: str, note: str = ""):
        conn.execute(
            "INSERT INTO history (item_id, at, action, status, note) VALUES (?, ?, ?, ?, ?)",
            (item_id, _now(), action, status, note),
        )

    # ----- adding ---------------------------------------------------------------------------

    def add_item(
        self,
        *,
        meeting_id: str,
        title: str,
        meeting_date: str,
        speakers: Mapping[str, str] | None = None,
        recap: str = "",
        script: str = "",
        kind: str = "episode",
        article: Mapping[str, Any] | None = None,
        body: str = "",
        checks_passed: bool | None = None,
        checks_note: str = "",
        auto_publish: bool = False,
        story_hash: str = "",
    ) -> DeskItem:
        """Add a new item for review. One item per kind and meeting_id.

        With ``auto_publish``, an item whose checks passed is published at once, with no press.
        ``story_hash`` is the story an episode's script was made from (``script_story``).
        """
        meeting_id = " ".join(str(meeting_id).split())
        if not meeting_id:
            raise ReviewError("meeting_id cannot be blank")
        if kind not in KINDS:
            raise ReviewError(f"kind must be one of {', '.join(KINDS)}")
        if kind == "article":
            article_json = _canonical(normalize_article(article))
            if speakers or recap or script:
                raise ReviewError("an article has no speakers, recap or script")
        else:
            if article is not None:
                raise ReviewError("an episode has no article")
            article_json = ""
        now = _now()
        try:
            with self._connect(write=True) as conn:
                cursor = conn.execute(
                    "INSERT INTO items (kind, meeting_id, body, title, meeting_date, speakers,"
                    " recap, script, article, status, checks_passed, checks_note, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'review', ?, ?, ?)",
                    (
                        kind,
                        meeting_id,
                        " ".join(str(body).split()),
                        str(title),
                        str(meeting_date),
                        json.dumps(normalize_speakers(speakers or {}), ensure_ascii=False),
                        _text(recap),
                        _text(script),
                        article_json,
                        None if checks_passed is None else int(bool(checks_passed)),
                        str(checks_note),
                        now,
                    ),
                )
                new_id = int(cursor.lastrowid or 0)
                self._made_from(conn, new_id, story_hash)
                history_note = str(checks_note)
                if not auto_publish:
                    history_note = REVIEW_ONLY_STAGE_NOTE + history_note
                self._log(conn, new_id, "staged", "review", history_note)
                if auto_publish and checks_passed:
                    item = self._load(conn, new_id)
                    self._publish(conn, item, by="auto-publish (checks passed)")
        except sqlite3.IntegrityError as exc:
            raise ReviewError(f"a {kind} for meeting {meeting_id!r} already exists") from exc
        item = self.get_item(new_id)
        assert item is not None
        return item

    # ----- reading --------------------------------------------------------------------------

    def get_item(self, item_id: int) -> DeskItem | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        return None if row is None else _row_to_item(row)

    def list_items(self, status: str | None = None) -> list[DeskItem]:
        query = "SELECT * FROM items"
        args: tuple[Any, ...] = ()
        if status is not None:
            if status not in STATUSES:
                raise ReviewError(f"status must be one of {', '.join(STATUSES)}")
            query += " WHERE status = ?"
            args = (status,)
        with self._connect() as conn:
            rows = conn.execute(query + " ORDER BY meeting_date DESC, id DESC", args).fetchall()
        return [_row_to_item(row) for row in rows]

    def history(self, item_id: int) -> list[HistoryEntry]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM history WHERE item_id = ? ORDER BY id DESC", (item_id,)
            ).fetchall()
        return [HistoryEntry(r["at"], r["action"], r["status"], r["note"]) for r in rows]

    # ----- editing --------------------------------------------------------------------------

    def update_content(
        self,
        item_id: int,
        *,
        speakers: Mapping[str, str] | None = None,
        recap: str | None = None,
        script: str | None = None,
        article: Mapping[str, Any] | None = None,
        evidence: Mapping[str, Any] | None = None,
        story_hash: str | None = None,
        action: str = "edited",
        note: str = "",
        checks_passed: bool | None = None,
        checks_note: str = "",
        expected_hash: str | None = None,
        expected_status: str | None = None,
        republish: bool = False,
        site: str = "",
    ) -> ContentUpdate:
        """Save new content. Any change sends the item back to review and clears publishing.

        With ``republish``, a change to a published item is published again in the same step, as
        a person's edit. ``site`` records the press for the public site (``IF_PUBLIC``, ``ALWAYS``).

        The check result and its report are replaced too: a new text has not been through the
        old text's check. Fields left as None keep their value. ``expected_hash`` refuses the save
        if the item changed since the caller read it (a redraft takes a while), and
        ``expected_status`` if it was published, held or killed since. ``evidence`` is what a
        redrafted article rests on; an edit of one keeps it (``evidence_for``). ``story_hash`` is
        the story a redrafted script was made from; an edit keeps that too.
        """
        with self._connect(write=True) as conn:
            old = self._load(conn, item_id)
            if expected_hash is not None and expected_hash != old.content_hash:
                raise TextChanged("the item changed while this ran; open it again and retry")
            if expected_status is not None and expected_status != old.status:
                raise StatusChanged(f"the item is now {old.status}; open it again and retry")
            if old.kind == "article":
                if speakers is not None or recap is not None or script is not None:
                    raise ReviewError("an article has no speakers, recap or script")
                new_article = normalize_article(article) if article is not None else old.article
                new_values: dict[str, Any] = {"article": new_article}
            else:
                if article is not None:
                    raise ReviewError("an episode has no article")
                new_values = {
                    "speakers": normalize_speakers(speakers)
                    if speakers is not None
                    else old.speakers,
                    "recap": _text(recap) if recap is not None else old.recap,
                    "script": _text(script) if script is not None else old.script,
                }
            new_hash = compute_content_hash(
                meeting_id=old.meeting_id,
                title=old.title,
                meeting_date=old.meeting_date,
                kind=old.kind,
                **new_values,
            )
            if evidence is not None:
                conn.execute(
                    "INSERT OR REPLACE INTO story_evidence VALUES (?, ?)",
                    (new_hash, _canonical(evidence)),
                )
            else:
                conn.execute(
                    "INSERT OR IGNORE INTO story_evidence"
                    " SELECT ?, evidence FROM story_evidence WHERE content_hash = ?",
                    (new_hash, old.content_hash),
                )
            if new_hash == old.content_hash:
                self._record_for_site(conn, old, site)
                return ContentUpdate(changed=False, previous_status=old.status, status=old.status)
            conn.execute(
                "UPDATE items SET speakers = ?, recap = ?, script = ?, article = ?,"
                " status = 'review', published_at = NULL, published_hash = NULL,"
                " published_by = NULL, note = ?, checks_passed = ?, checks_note = ?, updated_at = ?"
                " WHERE id = ?",
                (
                    json.dumps(new_values.get("speakers", {}), ensure_ascii=False),
                    new_values.get("recap", ""),
                    new_values.get("script", ""),
                    _canonical(new_values["article"]) if old.kind == "article" else "",
                    str(note) or old.note,
                    None if checks_passed is None else int(bool(checks_passed)),
                    str(checks_note),
                    _now(),
                    item_id,
                ),
            )
            if story_hash is not None:
                self._made_from(conn, item_id, story_hash)
            self._log(conn, item_id, action, "review", str(note))
            status = "review"
            if republish and old.status == "published":
                self._publish(conn, self._load(conn, item_id), by=EDITOR_EDITED)
                status = "published"
            self._record_for_site(conn, old, site)
        return ContentUpdate(changed=True, previous_status=old.status, status=status)

    def evidence_for(self, content_hash: str) -> dict[str, Any] | None:
        """The claims ("recap") and findings ("check") a redrafted story rests on, saved with its
        text. The run folder has only those of the run's own story."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT evidence FROM story_evidence WHERE content_hash = ?", (content_hash,)
            ).fetchone()
        return None if row is None else json.loads(row["evidence"])

    @staticmethod
    def _made_from(conn: sqlite3.Connection, item_id: int, story_hash: str) -> None:
        conn.execute("DELETE FROM script_story WHERE item_id = ?", (item_id,))
        if story_hash:
            conn.execute("INSERT INTO script_story VALUES (?, ?)", (item_id, story_hash))

    def script_story(self, item_id: int) -> str:
        """The content hash of the story an episode's script was made from, or "" for a script
        made from a recap (a roundup's, or one from before scripts were made from the story)."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT story_hash FROM script_story WHERE item_id = ?", (item_id,)
            ).fetchone()
        return "" if row is None else str(row["story_hash"])

    # ----- state changes --------------------------------------------------------------------

    def recheck_staged(
        self,
        meeting_id: str,
        *,
        kind: str,
        passed: bool,
        report: str,
        recap: str = "",
        script: str = "",
        article: Mapping[str, Any] | None = None,
        title: str | None = None,
        replace: bool = False,
        story_hash: str = "",
    ) -> DeskItem:
        """Revalidate a failed draft and publish it atomically if it passes.

        The draft must be unchanged, unless ``replace``: then an article repaired since takes
        its place, title and all. Either way the item must be untouched by an editor."""
        with self._connect(write=True) as conn:
            row = conn.execute(
                "SELECT * FROM items WHERE kind = ? AND meeting_id = ?",
                (kind, " ".join(meeting_id.split())),
            ).fetchone()
            if row is None:
                raise ReviewError(f"no staged {kind} for meeting {meeting_id!r}")
            item = _row_to_item(row)
            matches = (
                item.article == normalize_article(article)
                if kind == "article"
                else (item.recap, item.script) == (_text(recap), _text(script))
            )
            replacing = replace and kind == "article" and not matches
            if not matches and not replacing:
                raise ReviewError(f"{kind} {item.id} differs from this meeting run")
            if item.status == "published" and item.published_hash == item.content_hash:
                return item
            waiting = item.status == "review" or _system_held(conn, item)
            if not waiting or item.checks_passed is not False:
                raise ReviewError(f"{kind} {item.id} is not a failed staged draft")
            history = conn.execute(
                "SELECT action, note FROM history WHERE item_id = ?", (item.id,)
            ).fetchall()
            if not is_untouched_automatic_stage(
                [(row["action"], row["note"]) for row in history], kind
            ):
                raise ReviewError(
                    f"{kind} {item.id} has editor desk changes, requested review, "
                    "or no staging history"
                )
            if replacing:
                conn.execute(
                    "UPDATE items SET article = ?, title = ? WHERE id = ?",
                    (
                        _canonical(normalize_article(article)),
                        item.title if title is None else str(title),
                        item.id,
                    ),
                )
            conn.execute(
                "UPDATE items SET checks_passed = ?, checks_note = ?, updated_at = ? WHERE id = ?",
                (int(passed), report, _now(), item.id),
            )
            self._made_from(conn, item.id, story_hash)
            item = self._load(conn, item.id)
            self._log(conn, item.id, "rechecked", "review", report)
            if passed:
                self._publish(conn, item, by="auto-publish (recheck passed)")
            return self._load(conn, item.id)

    def item_for(self, meeting_id: str, kind: str) -> DeskItem | None:
        """The desk's item of one kind for a meeting, or None."""
        if kind not in KINDS:
            raise ReviewError(f"kind must be one of {', '.join(KINDS)}")
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM items WHERE kind = ? AND meeting_id = ?",
                (kind, " ".join(str(meeting_id).split())),
            ).fetchone()
        return None if row is None else _row_to_item(row)

    def replace_staged(
        self,
        meeting_id: str,
        *,
        kind: str,
        passed: bool,
        report: str,
        title: str | None = None,
        body: str | None = None,
        speakers: Mapping[str, str] | None = None,
        recap: str = "",
        script: str = "",
        article: Mapping[str, Any] | None = None,
        auto_publish: bool = True,
        story_hash: str = "",
    ) -> DeskItem:
        """A redo: replace an existing item's content with a new run's, then settle its status.

        The item keeps its id and its place on the desk. The new content, its check result and
        the report replace the old. A passing item is published (unless ``auto_publish`` is
        false); a failing one waits in review. A held item stays held, unless its new content
        passes and the item had been published before (Scott's rule: passing content that was
        already public goes public again).
        """
        if kind not in KINDS:
            raise ReviewError(f"kind must be one of {', '.join(KINDS)}")
        meeting_id = " ".join(str(meeting_id).split())
        with self._connect(write=True) as conn:
            row = conn.execute(
                "SELECT * FROM items WHERE kind = ? AND meeting_id = ?", (kind, meeting_id)
            ).fetchone()
            if row is None:
                raise ReviewError(f"no {kind} for meeting {meeting_id!r}")
            old = _row_to_item(row)
            system_held = _system_held(conn, old)
            published_before = old.status == "published" or bool(
                conn.execute(
                    "SELECT 1 FROM history WHERE item_id = ? AND action = 'published' LIMIT 1",
                    (old.id,),
                ).fetchone()
            )
            if kind == "article":
                new_values: dict[str, Any] = {
                    "article": normalize_article(article) if article is not None else old.article
                }
            else:
                new_values = {
                    "speakers": normalize_speakers(speakers)
                    if speakers is not None
                    else old.speakers,
                    "recap": _text(recap) if recap is not None else old.recap,
                    "script": _text(script) if script is not None else old.script,
                }
            now = _now()
            conn.execute(
                "UPDATE items SET title = ?, body = ?, speakers = ?, recap = ?, script = ?,"
                " article = ?, status = 'review', published_at = NULL, published_hash = NULL,"
                " published_by = NULL, checks_passed = ?, checks_note = ?, updated_at = ?"
                " WHERE id = ?",
                (
                    old.title if title is None else str(title),
                    old.body if body is None else " ".join(str(body).split()),
                    json.dumps(new_values.get("speakers", old.speakers), ensure_ascii=False),
                    new_values.get("recap", ""),
                    new_values.get("script", ""),
                    _canonical(new_values["article"]) if kind == "article" else "",
                    int(bool(passed)),
                    str(report),
                    now,
                    old.id,
                ),
            )
            self._made_from(conn, old.id, story_hash)
            asked = "" if auto_publish else REVIEW_ONLY_STAGE_NOTE
            self._log(conn, old.id, "redone", "review", asked + str(report))
            item = self._load(conn, old.id)
            editor_held = old.status == "held" and not system_held
            if passed and auto_publish and (not editor_held or published_before):
                self._publish(conn, item, by="auto-publish (redo passed)")
            elif editor_held:
                conn.execute(
                    "UPDATE items SET status = 'held', updated_at = ? WHERE id = ?", (now, old.id)
                )
                self._log(
                    conn,
                    old.id,
                    "held",
                    "held",
                    "redo: held, not published before",
                )
            return self._load(conn, old.id)

    def hold_did_not_run(self, item_id: int, reason: str) -> DeskItem:
        """Hold a story that still fails its checks: it stays off the site, and a later run
        may still repair it. Anything an editor touched, saved, or staged for review, and
        anything that did not fail its check, is left exactly as it is."""
        note = DID_NOT_RUN + reason
        with self._connect(write=True) as conn:
            item = self._load(conn, item_id)
            history = conn.execute(
                "SELECT action, note FROM history WHERE item_id = ?", (item_id,)
            ).fetchall()
            ours = item.checks_passed is False and is_untouched_automatic_stage(
                [(row["action"], row["note"]) for row in history]
            )
            # Logged again on a later failure, so the newest history entry says why it is held.
            if ours and (item.status == "review" or _system_held(conn, item)):
                conn.execute(
                    "UPDATE items SET status = 'held', note = ?, updated_at = ? WHERE id = ?",
                    (note, _now(), item_id),
                )
                self._log(conn, item_id, "held", "held", note)
            return self._load(conn, item_id)

    def _publish(self, conn: sqlite3.Connection, item: DeskItem, *, by: str) -> None:
        now = _now()
        conn.execute(
            "UPDATE items SET status = 'published', published_at = ?, published_hash = ?,"
            " published_by = ?, updated_at = ?,"
            " note = CASE WHEN note LIKE ? THEN '' ELSE note END WHERE id = ?",
            (now, item.content_hash, by, now, DID_NOT_RUN + "%", item.id),
        )
        self._log(conn, item.id, "published", "published", by)

    def publish(
        self,
        item_id: int,
        *,
        by: str = EDITOR,
        expected_hash: str | None = None,
        site: str = "",
    ) -> bool:
        """Publish the content, optionally requiring a match with the reviewed hash."""
        with self._connect(write=True) as conn:
            item = self._load(conn, item_id)
            if expected_hash is not None and item.content_hash != expected_hash:
                raise TextChanged("the item changed before publication; review it again")
            if item.status == "killed":
                raise ReviewError("a killed item cannot be published; edit or redraft it first")
            if item.status == "published" and item.published_hash == item.content_hash:
                self._record_for_site(conn, item, site)
                return False
            self._publish(conn, item, by=by)
            self._record_for_site(conn, item, site)
        return True

    def _set_status(
        self, item_id: int, status: str, action: str, note: str, site: str = ""
    ) -> bool:
        with self._connect(write=True) as conn:
            item = self._load(conn, item_id)
            # An editor's hold on a story the system holds is a new fact: it is recorded, and
            # it stops every automatic retry.
            over_system = status == "held" and _system_held(conn, item)
            if item.status == status and not over_system:
                self._record_for_site(conn, item, site)
                return False
            if over_system and not note:
                conn.execute("UPDATE items SET note = '' WHERE id = ?", (item_id,))
            conn.execute(
                "UPDATE items SET status = ?, published_at = NULL, published_hash = NULL,"
                " published_by = NULL, note = CASE WHEN ? = '' THEN note ELSE ? END,"
                " updated_at = ? WHERE id = ?",
                (status, note, note, _now(), item_id),
            )
            self._log(conn, item_id, action, status, note)
            self._record_for_site(conn, item, site)
        return True

    def hold(self, item_id: int, note: str = "", *, site: str = "") -> bool:
        """Set the item aside. A published item is unpublished. False if already held."""
        return self._set_status(item_id, "held", "held", str(note), site)

    def kill(self, item_id: int, note: str = "", *, site: str = "") -> bool:
        """The item will not run. A published item is unpublished. False if already killed."""
        return self._set_status(item_id, "killed", "killed", str(note), site)

    # ----- the public site ------------------------------------------------------------------

    def _record_for_site(self, conn: sqlite3.Connection, before: DeskItem, site: str) -> None:
        """Record that the public site must follow the item's state now, in the same transaction
        as the press itself: a crash between the two would forget a takedown.

        It replaces the item's earlier press under a new id, so a publish run already going
        cannot settle this one."""
        after = self._load(conn, before.id).status
        if site == ALWAYS or (site == IF_PUBLIC and "published" in (before.status, after)):
            conn.execute(
                "INSERT OR REPLACE INTO site_changes (item_id, wanted, state)"
                " VALUES (?, ?, 'waiting')",
                (before.id, "on" if after == "published" else "off"),
            )

    def start_site_changes(self, changes: list[SiteChange]) -> None:
        """Mark the presses an update works on now; a later one waits for the next update. What
        an earlier try failed on is forgotten: this one says its own."""
        with self._connect(write=True) as conn:
            conn.executemany(
                "UPDATE site_changes SET state = 'updating', reason = '' WHERE id = ?",
                [(change.id,) for change in changes],
            )

    def settle_site_change(self, change: SiteChange, state: str, reason: str = "") -> None:
        with self._connect(write=True) as conn:
            conn.execute(
                "UPDATE site_changes SET state = ?, reason = ? WHERE id = ?",
                (state, reason, change.id),
            )

    def site_change(self, item_id: int) -> SiteChange | None:
        return self.site_changes().get(item_id)

    def site_changes(self) -> dict[int, SiteChange]:
        """Every item's last press that changed the public site, by item id."""
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM site_changes").fetchall()
        return {row["item_id"]: SiteChange(**dict(row)) for row in rows}

    def open_site_changes(self) -> list[SiteChange]:
        """The presses the site does not show yet: waiting, or failed and to be tried again."""
        return [change for change in self.site_changes().values() if change.state != "done"]

    # ----- audio ----------------------------------------------------------------------------

    def record_audio_request(self, item_id: int) -> AudioRequest:
        """Record a request to regenerate audio for the item's current content."""
        with self._connect(write=True) as conn:
            item = self._load(conn, item_id)
            if item.kind != "episode":
                raise ReviewError("only an episode has audio")
            requested_at = _now()
            cursor = conn.execute(
                "INSERT INTO audio_requests (item_id, requested_at, content_hash) VALUES (?, ?, ?)",
                (item_id, requested_at, item.content_hash),
            )
            request_id = int(cursor.lastrowid or 0)
        return AudioRequest(request_id, item_id, requested_at, item.content_hash)

    def list_audio_requests(self, item_id: int) -> list[AudioRequest]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audio_requests WHERE item_id = ? ORDER BY id DESC", (item_id,)
            ).fetchall()
        return [
            AudioRequest(row["id"], row["item_id"], row["requested_at"], row["content_hash"])
            for row in rows
        ]
