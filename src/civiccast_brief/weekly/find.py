"""Find the city's meetings for a weekly run, from the sources in ``sources.json``.

- A **PrimeGov** portal lists every meeting with its documents. A meeting whose video is on
  YouTube carries that link, an HTML agenda becomes the run's ``agenda.txt``, and its packet
  and minutes become ``documents.json`` (fetched when the run gets to them).
- A **YouTube** channel's public feed lists its newest videos. A title must name one of the
  source's bodies, or another body the city's sources list: a city's channel carries all its
  bodies' meetings, and setup names only the bodies its newest titles showed. A title may name
  a body another way ("Water Advisory Board" for "Water Board", "PCDC" for its initials), and
  on a channel of one body a title that names only a sitting ("Regular Meeting") is that body's.
  A title that names no body is kept, with that reason, only when it reads as a meeting.
- A **Granicus** archive lists its clips with their names and dates.
- A **Cablecast** site lists its shows that have a video; a title must name one of the source's
  bodies (the site also carries shows that are not meetings).
- A **CivicClerk**, **eScribe** or **Vimeo** source also lists meetings with a direct media
  address (MP4 or HLS) and, usually, the source's own caption file. The meeting's day is the
  one its title names, else the listing's date. A meeting whose source lists media but no
  captions is runnable: the run transcribes its audio on this machine. One that lists no media
  at all is kept with that reason.
- A **Laserfiche**, **CivicPlus**, **CivicClerk**, **eScribe**, **CivicWeb**, **web page** or **Google Drive**
  source lists a body's agendas, packets and minutes by date, and no video
  (:mod:`civiccast_brief.weekly.listed`). They go with the video meeting of the same body on the
  same day; a day with documents and no video is kept with that reason.

The same video found by two sources is one meeting; the portal's agenda and documents go
with it. A portal meeting with no video gives its agenda and documents to the same body's
video meeting that day, when the name's core words agree and only one video matches; a
meeting that cannot be run (no video, or a body no source covers) is kept with the reason,
so the run reports it instead of passing over it.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from functools import partial
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

from civiccast_brief.citybuild.read import shortened_match
from civiccast_brief.record.records.portal import body_name
from civiccast_brief.record.video.watch import title_day
from civiccast_brief.record.video.youtube.classify import MeetingClassifier
from civiccast_brief.sources import MeetingCorrection, Source

_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def youtube_link(key: str) -> str:
    """The watch page of a "youtube:<id>" meeting key."""
    return f"https://www.youtube.com/watch?v={key.removeprefix('youtube:')}"


@dataclass(frozen=True)
class Agenda:
    """An agenda as the pipeline reads it: where it came from and its item lines."""

    source_url: str
    items: tuple[str, ...]

    def text(self, retrieved: date) -> str:
        lines = [f"Source: {self.source_url}", f"Retrieved {retrieved.isoformat()}", "AGENDA"]
        return "\n".join([*lines, *self.items]) + "\n"


@dataclass(frozen=True)
class Found:
    """One meeting. ``video`` is a YouTube id or a Granicus clip id; empty when there is none."""

    body: str
    day: date
    title: str
    source_id: str
    video: str = ""
    granicus_host: str = ""
    granicus_view_id: int | None = None
    cablecast_host: str = ""
    #: A direct media address (MP4 or HLS) for a CivicClerk, eScribe or Vimeo meeting.
    media_url: str = ""
    #: The source's public caption file (usually VTT), when it exposes one.
    captions_url: str = ""
    agenda: Agenda | None = None
    #: Fetches the agenda when called, for a meeting read from before the window: its agenda is
    #: fetched only if a month title joins a video to it.
    agenda_fetch: Callable[[], Agenda | None] | None = field(
        default=None, compare=False, repr=False
    )
    #: Fetches the meeting's documents when called: (documents.json data, report lines). None
    #: when the source lists no documents (a channel or an archive).
    documents: Callable[[], tuple[dict[str, Any], list[str]]] | None = field(
        default=None, compare=False, repr=False
    )
    #: Asks the source for (media, captions) links again just before the meeting is run, for
    #: links that expire during a long run (Vimeo). None when the listed links stay good.
    fresh_links: Callable[[], tuple[str, str | None]] | None = field(
        default=None, compare=False, repr=False
    )
    #: Why this meeting cannot be run; empty when it can.
    reason: str = ""
    #: Explicit, reviewed link from an upload to the official record for this sitting.
    official_record: MeetingCorrection | None = None
    #: Stable public watch page when the playable media address can expire.
    video_url: str = ""

    @property
    def link(self) -> str:
        """Where a person can watch the meeting; empty when the source gives no address."""
        if self.key.startswith("youtube:"):
            return youtube_link(self.key)
        return self.video_url or self.media_url

    @property
    def key(self) -> str:
        if self.granicus_host:
            return f"granicus:{self.granicus_host}/{self.video}"
        if self.cablecast_host:
            return f"cablecast:{self.cablecast_host}/{self.video}"
        if self.media_url:
            return f"{self.source_id}/{self.video}"
        if self.video:
            return f"youtube:{self.video}"
        return f"{self.source_id}:{self.day.isoformat()}:{self.title}"


@dataclass
class Listers:
    """How each kind of source is read. The command line passes the real readers."""

    #: (portal url, first day, last day) -> meetings with .title, .start, .video_url, .documents
    primegov: Callable[[str, date, date], Sequence[Any]] | None = None
    #: (meeting) -> Agenda, or None when the meeting has no HTML agenda
    primegov_agenda: Callable[[str, Any], Agenda | None] | None = None
    #: (portal url, meeting, body) -> (documents.json data, report lines); fetched when called
    primegov_documents: Callable[[str, Any, str], tuple[dict[str, Any], list[str]]] | None = None
    #: (channel id) -> listings with .video_id, .title, .published
    youtube: Callable[[str], Sequence[Any]] | None = None
    #: (host, view id) -> clips with .clip_id, .name, .date ("October 6, 2026")
    granicus: Callable[[str, int], Sequence[Any]] | None = None
    #: (host, view id, clip id) -> the clip's HTML agenda, or None when it has none
    granicus_agenda: Callable[[str, int, int], Agenda | None] | None = None
    #: (host) -> shows with .show_id, .name, .date ("October 6, 2026"); only shows with a video
    cablecast: Callable[[str], Sequence[Any]] | None = None
    #: (tenant or account, first day, last day) -> VideoListings with .video_id, .title,
    #: .published, .media_url, .captions_url
    civicclerk: Callable[[str, date, date], Sequence[Any]] | None = None
    escribe: Callable[[str, date, date], Sequence[Any]] | None = None
    vimeo: Callable[[str, date, date], Sequence[Any]] | None = None
    #: (source, first day, last day) -> listed.Doc rows, for the kinds in listed.KINDS
    documents: Callable[[Source, date, date], Sequence[Any]] | None = None
    #: (one meeting's listed.Doc rows) -> (documents.json data, report lines); fetched when called
    read_documents: Callable[[Sequence[Any]], tuple[dict[str, Any], list[str]]] | None = None
    correction_documents: (
        Callable[[MeetingCorrection, str], tuple[dict[str, Any], list[str]]] | None
    ) = None
    classifier: MeetingClassifier = field(default_factory=MeetingClassifier)
    #: The city's name (city.json): a title may leave it off a body's name.
    city: str = ""
    #: What a reader could not read while it read the rest of its source. :func:`find_meetings`
    #: reports each one as that source's problem, as it does a source that could not be read.
    problems: list[str] = field(default_factory=list)
    #: The parts of a source that could not be read (one page, one document list), each after its
    #: source's id. They are reported, and do not make the run a failed one.
    partial: list[str] = field(default_factory=list)


def _fold(text: str) -> str:
    text = text.replace("&", " and ").lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def _without_and(text: str) -> str:
    """``text`` folded with "and" dropped: a title may write "Parks, Recreation & Open Space" as
    "Parks, Recreation Open Space", leaving out the "&" the body names."""
    return " ".join(w for w in _fold(text).split() if w != "and")


def match_body(title: str, bodies: Iterable[str], city: str = "") -> str:
    """The listed body a title names, or "" when it names none of them.

    The body the title names must be the listed body, or the listed body must appear in the
    title as whole words. When several do, the longest wins ("Planning and Zoning Commission"
    over "Commission"). A title may also leave off the city's name and a trailing "Meeting",
    by the same rule as ``city check`` (``citybuild.read.shortened_match``). "and" and "&" are
    the same word, and a title may leave it out altogether.
    """
    hits: list[str] = []
    # Also without a short name in parentheses: "Longmont Housing Authority(LHA) Advisory Board".
    for text in dict.fromkeys((title, re.sub(r"\s*\([^)]*\)\s*", " ", title))):
        named = _fold(body_name(text))
        folded = f" {_fold(text)} "
        no_and_named = f" {_without_and(body_name(text))} "
        no_and_folded = f" {_without_and(text)} "
        lowered = " ".join(text.casefold().split())
        hits += [
            b
            for b in bodies
            if _fold(b) == named
            or f" {_fold(b)} " in folded
            or shortened_match(b, lowered, city)
            or f" {_without_and(b)} " == no_and_named
            or f" {_without_and(b)} " in no_and_folded
        ]
    if hits:
        return max(hits, key=len)
    return _core_match(title, bodies, city) or _initials_match(title, bodies)


def ambiguous_body(title: str, bodies: Iterable[str], city: str = "") -> tuple[str, ...]:
    """The listed bodies a title could equally name, when it names no one of them.

    "Longmont Housing Authority Board" names neither the "... Advisory Board" nor the "... Board
    of Commissioners": both have the core "housing authority" and the title does not say which.
    Reported so the run says so, instead of guessing.
    """
    bodies = list(bodies)
    if match_body(title, bodies, city):
        return ()
    return tuple(_core_candidates(title, bodies, city))


#: Words that say what kind of body it is, not which one. A channel and a portal often write one
#: body two ways: "Water Advisory Board" and "Water Board", "Library Board" and "Library Advisory
#: Board", "Arts in Public Places Commission" and "Art in Public Places Board".
_KIND_WORDS = frozenset(
    {"board", "commission", "commissioners", "committee", "advisory", "panel", "of", "the"}
)


def _core(text: str, city: str, *, title: bool = False) -> list[str]:
    """The words that tell one body from another: no kind word, no city name, no plural s.

    A title's "Meeting" goes too. A body's stays: a source whose bodies are named
    "LOVELAND CITY COUNCIL MEETING" and "... STUDY SESSION" keeps them apart that way."""
    city_words = set(_fold(city).split()) | ({"meeting"} if title else set())
    words = [w for w in _fold(text).split() if w not in _KIND_WORDS and w not in city_words]
    return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in words]


def _core_candidates(title: str, bodies: Iterable[str], city: str) -> list[str]:
    """The listed bodies whose core words are the longest core of the body the title names.

    "Water Advisory Board - October 2026" names "Water Board". A body of two or more core words
    may also start a longer name: "Housing and Human Services Advisory Education Hearing" names
    "Housing and Human Service Advisory Board". Two bodies with one core ("Longmont Housing
    Authority Advisory Board" and "... Board of Commissioners") both come back.
    """
    named = _core(re.sub(r"\([^)]*\)", " ", body_name(title)), city, title=True)
    if not named:
        return []
    hits = []
    for body in bodies:
        core = _core(re.sub(r"\([^)]*\)", " ", body), city)
        if not core:
            continue
        if core == named or (len(core) >= 2 and named[: len(core)] == core):
            hits.append((len(core), body))
    if not hits:
        return []
    best = max(n for n, _ in hits)
    return [b for n, b in hits if n == best]


def _core_match(title: str, bodies: Iterable[str], city: str) -> str:
    """The one listed body whose core words are the core of the body the title names, or ""."""
    top = _core_candidates(title, bodies, city)
    return top[0] if len(top) == 1 else ""


def _initials(name: str, small_words: bool) -> str:
    words = [
        w for w in _fold(name).split() if w != "and" and (small_words or w not in {"of", "the"})
    ]
    return "".join(w[0] for w in words).upper()


def _initials_match(title: str, bodies: Iterable[str]) -> str:
    """The one listed body a title names by its initials: "PCDC" for "Planning & Community
    Development Commission", "BOT" for "Board of Trustees". Only a word of three or more capital
    letters counts."""
    shorts = set(re.findall(r"\b[A-Z]{3,}\b", title))
    if not shorts:
        return ""
    hits = [b for b in bodies if shorts & {_initials(b, True), _initials(b, False)}]
    return max(hits, key=len) if hits else ""


def youtube_id(url: str | None) -> str:
    """The video id of a YouTube watch link, or ""."""
    if not url:
        return ""
    parts = urlsplit(url)
    host = (parts.hostname or "").removeprefix("www.").removeprefix("m.")
    if host == "youtu.be":
        candidate = parts.path.strip("/")
    elif host.endswith("youtube.com"):
        candidate = (parse_qs(parts.query).get("v") or [""])[0]
    else:
        return ""
    return candidate if _VIDEO_ID.match(candidate) else ""


def _day(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    for parse in (
        lambda t: datetime.fromisoformat(t).date(),
        lambda t: datetime.strptime(t, "%B %d, %Y").date(),
        lambda t: datetime.strptime(t, "%Y%m%d").date(),
        # an eScribe calendar's "2026/11/05 09:00:00"
        lambda t: datetime.strptime(t[:19], "%Y/%m/%d %H:%M:%S").date(),
        # a Vimeo feed's RFC 2822 "Wed, 11 Nov 2026 21:52:16 -0500"
        lambda t: parsedate_to_datetime(t).date(),
    ):
        try:
            return parse(text)
        except (ValueError, TypeError):
            continue
    return None


PORTAL_NO_VIDEO = "the portal lists no video for this meeting"


def _primegov(
    source: Source, first: date, last: date, listers: Listers, *, run_first: date | None = None
) -> list[Found]:
    found: list[Found] = []
    for meeting in listers.primegov(source.url, first, last):  # type: ignore[misc]
        title = str(meeting.title)
        body = match_body(title, source.bodies, listers.city)
        if not body:
            continue
        day = _day(meeting.start)
        if day is None:
            continue
        # A meeting before the run's first day is only a month-title join candidate: its agenda is
        # fetched if and when a video joins it, never for a meeting the run passes over.
        early = run_first is not None and day < run_first
        video = youtube_id(meeting.video_url)
        agenda = None
        agenda_fetch = None
        if listers.primegov_agenda is not None:
            if early:
                agenda_fetch = partial(listers.primegov_agenda, source.url, meeting)
            else:
                agenda = listers.primegov_agenda(source.url, meeting)
        reason = "" if video else PORTAL_NO_VIDEO
        if "cancel" in title.lower():
            reason = "the meeting was cancelled"
        documents = None
        if listers.primegov_documents is not None:
            fetch = listers.primegov_documents
            documents = partial(fetch, source.url, meeting, body)
        found.append(
            Found(
                body,
                day,
                title,
                source.id,
                video,
                agenda=agenda,
                agenda_fetch=agenda_fetch,
                documents=documents,
                reason=reason,
            )
        )
    return found


NO_MEETING_DAY = "the title names no meeting day"
#: A dateless title may name a month and year ("... - November 2026") and join that month's one
#: listed meeting for its body. The whole month up to the posting day must be fetched for the
#: join to be trusted, so a run with a month title reaches back two months; a run without one
#: keeps the normal two days.
_JOIN_LOOKBACK = timedelta(days=2)
_MONTH_LOOKBACK = timedelta(days=62)

_MONTH_YEAR = re.compile(
    r"\b(january|february|march|april|may|june|july|august|september|october|november|december"
    r"|jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec)\.?\s*,?\s*(\d{4})\b",
    re.IGNORECASE,
)
_MONTH_NUMBERS = {
    name: number
    for number, names in enumerate(
        (
            ("january", "jan"),
            ("february", "feb"),
            ("march", "mar"),
            ("april", "apr"),
            ("may",),
            ("june", "jun"),
            ("july", "jul"),
            ("august", "aug"),
            ("september", "sept", "sep"),
            ("october", "oct"),
            ("november", "nov"),
            ("december", "dec"),
        ),
        start=1,
    )
    for name in names
}


def _month_year(title: str) -> tuple[int, int] | None:
    """The one (year, month) a dateless title names, or None when it names none or several."""
    named = {
        (int(year), _MONTH_NUMBERS[month.casefold()]) for month, year in _MONTH_YEAR.findall(title)
    }
    return named.pop() if len(named) == 1 else None


def _day_reason(title: str, last: date) -> str:
    """Why a channel video of a known body cannot run yet, or ''."""
    named = title_day(title)
    if named is None:
        # Without a listed meeting to join, an upload day is not the meeting's day.
        return NO_MEETING_DAY
    if named > last:
        # A live stream is listed days before it starts; it has no captions yet.
        return f"the meeting is on {named.isoformat()}, after this run"
    return ""


def _youtube(
    source: Source,
    first: date,
    last: date,
    listers: Listers,
    *,
    videos: Sequence[Any] | None = None,
) -> list[Found]:
    found: list[Found] = []
    feed = videos if videos is not None else listers.youtube(source.channel_id)  # type: ignore[misc]
    corrections = {one.video_id: one for one in source.meeting_corrections}
    for video in feed:
        video_id = str(video.video_id)
        correction = corrections.get(video_id)
        title = correction.title if correction else str(video.title)
        posted = _day(video.published)
        # The meeting's day is the one its title names; the video goes up later, often the next
        # day in UTC and sometimes weeks after. A video posted in the days is listed even when
        # its meeting was before them, so a late video is not passed over.
        named = correction.day if correction else title_day(title)
        day = named or posted
        in_days = any(d is not None and first <= d <= last for d in (day, posted))
        if day is None or not in_days:
            continue
        # A title that does not read as a meeting is kept only when it names a body, here or in
        # another of the city's sources (find_meetings drops the rest): "11-17-26 Planning Board
        # Meeting" and "Water Board Meeting" have no meeting keyword.
        body = match_body(title, source.bodies, listers.city) or _only_body(title, source, listers)
        documents = None
        if body and correction:
            if correction.day > last:
                reason = f"the meeting is on {correction.day.isoformat()}, after this run"
            elif listers.correction_documents is None:
                reason = "no reader for the corrected meeting's official CivicWeb record"
            else:
                reason = ""
                documents = partial(listers.correction_documents, correction, body)
        elif body:
            reason = _day_reason(title, last)
        else:
            reason = f"the title names no body this source covers ({body_name(title)})"
        found.append(
            Found(
                body,
                day,
                title,
                source.id,
                video_id,
                documents=documents,
                reason=reason,
                official_record=correction,
            )
        )
    return found


#: Words a channel of one body puts in a title instead of the body's name:
#: "November 10, 2026 Regular Meeting", "August 25, 2026 Work Session".
_SITTING_WORDS = frozenset(
    {"regular", "special", "work", "study", "session", "workshop", "retreat", "budget", "emergency"}
)


def _only_body(title: str, source: Source, listers: Listers) -> str:
    """The source's one body, for a title that names only a sitting and a date."""
    if len(source.bodies) != 1:
        return ""
    words = meeting_name(title, listers.city).split()
    return source.bodies[0] if words and set(words) <= _SITTING_WORDS else ""


_DISTINGUISHING_WORDS = frozenset(
    {
        "workshop",
        "special",
        "study",
        "joint",
        "budget",
        "retreat",
        "executive",
        "regular",
        "emergency",
        "hearing",
    }
)


def _distinguishing_words(title: str) -> set[str]:
    return set(re.findall(r"[a-z]+", title.casefold())) & _DISTINGUISHING_WORDS


def _join_dateless_youtube(
    by_key: dict[str, Found],
    listed: Sequence[Found],
    early: Sequence[Found],
    fetched_first: date,
    problems: list[str],
) -> set[str]:
    """Assign dateless channel videos to listed meetings, one video per day.

    A title that names a month and year and no day joins that month's one listed meeting of its
    body on or before the day the video was posted, and only when the whole month from its first
    day was fetched (``fetched_first``). Two rows for the same meeting in two sources are one
    match; two meetings of one body on one day are one day too, and block the join only when
    their titles name different kinds of sitting. Any other dateless title joins a listed
    meeting of its body within the two days before it was posted.

    ``early`` are PrimeGov meetings from before the window. They are month candidates only: one
    that a month title joins gives its agenda and documents to the video, and never appears as a
    meeting of its own.
    """
    videos = [
        (key, meeting)
        for key, meeting in by_key.items()
        if key.startswith("youtube:") and meeting.body and meeting.reason == NO_MEETING_DAY
    ]
    claimed: set[tuple[str, date]] = set()
    assigned: set[str] = set()
    early_ids = {id(meeting) for meeting in early}

    def assign(key: str, video: Found, meeting: Found) -> None:
        claimed.add((meeting.body, meeting.day))
        assigned.add(key)
        joined = replace(video, day=meeting.day, reason="")
        if id(meeting) in early_ids:
            # An early meeting is not in the run on its own, so its records are merged now, its
            # agenda fetched only because a video joined it.
            agenda = meeting.agenda
            if agenda is None and meeting.agenda_fetch is not None:
                try:
                    agenda = meeting.agenda_fetch()
                except Exception as exc:  # noqa: BLE001 - one agenda must not stop the run
                    problems.append(f"{meeting.source_id}: agenda of {meeting.day}: {exc}")
            joined = replace(
                joined,
                agenda=joined.agenda or agenda,
                documents=_chain(joined.documents, meeting.documents),
            )
        by_key[key] = joined

    # A date a dated video already holds is not joined to a month title as well.
    held = {
        (meeting.body, meeting.day)
        for key, meeting in by_key.items()
        if key.startswith("youtube:") and meeting.body and title_day(meeting.title) is not None
    }
    # A month title may name a meeting any source lists, not only a documents source.
    month_listed = [
        *listed,
        *early,
        *[meeting for meeting in by_key.values() if not meeting.video and meeting.body],
    ]
    month_videos: dict[str, tuple[int, int]] = {}
    for key, video in videos:
        month = _month_year(video.title)
        if month is None:
            continue
        month_videos[key] = month
        year, number = month
        # The month's start must have been fetched. Otherwise an earlier meeting of the same
        # month is unseen and the one day that was fetched is not provably the only one.
        if fetched_first > date(year, number, 1):
            continue
        by_day: dict[date, list[Found]] = {}
        for meeting in month_listed:
            if (
                meeting.body == video.body
                and (meeting.day.year, meeting.day.month) == (year, number)
                and meeting.day <= video.day
            ):
                by_day.setdefault(meeting.day, []).append(meeting)
        # One day is one match however many sources list it. Two meetings of the body on that
        # day are one day too, unless their titles name different kinds of sitting.
        if len(by_day) != 1:
            continue
        [(day, same_day)] = by_day.items()
        kinds = {frozenset(_distinguishing_words(meeting.title)) for meeting in same_day}
        # A day whose meeting has a video of its own is that video's, not this one's.
        taken = any(meeting.video not in ("", video.video) for meeting in same_day)
        if len(kinds) == 1 and not taken and (video.body, day) not in claimed | held:
            assign(key, video, same_day[0])

    candidates = {
        key: [
            meeting
            for meeting in listed
            if meeting.body == video.body and video.day - _JOIN_LOOKBACK <= meeting.day <= video.day
        ]
        for key, video in videos
        if key not in month_videos
    }

    for key, video in videos:
        if key in month_videos:
            continue
        words = _distinguishing_words(video.title)
        matches = [
            meeting
            for meeting in candidates[key]
            if (meeting.body, meeting.day) not in claimed
            and words & _distinguishing_words(meeting.title)
        ]
        if len(matches) == 1:
            assign(key, video, matches[0])

    changed = True
    while changed:
        changed = False
        for key, video in videos:
            if key in assigned or key in month_videos:
                continue
            remaining = [
                meeting for meeting in candidates[key] if (meeting.body, meeting.day) not in claimed
            ]
            if len(remaining) == 1:
                assign(key, video, remaining[0])
                changed = True
    return assigned


def _granicus(source: Source, first: date, last: date, listers: Listers) -> list[Found]:
    found: list[Found] = []
    view_id = int(source.view_id)
    for clip in listers.granicus(source.host, view_id):  # type: ignore[misc]
        day = _day(clip.date)
        if day is None or not first <= day <= last:
            continue
        title = str(clip.name)
        body = match_body(title, source.bodies, listers.city) or (
            source.bodies[0] if len(source.bodies) == 1 else ""
        )
        reason = "" if body else "the clip name names no body this source covers"
        agenda = None
        if listers.granicus_agenda:
            try:
                agenda = listers.granicus_agenda(source.host, view_id, int(clip.clip_id))
            except Exception:  # noqa: BLE001 - a clip without its agenda is still found
                agenda = None
        found.append(
            Found(
                body,
                day,
                title,
                source.id,
                str(clip.clip_id),
                granicus_host=source.host,
                granicus_view_id=view_id,
                agenda=agenda,
                reason=reason,
            )
        )
    return found


def _cablecast(source: Source, first: date, last: date, listers: Listers) -> list[Found]:
    found: list[Found] = []
    for show in listers.cablecast(source.host):  # type: ignore[misc]
        day = _day(show.date)
        if day is None or not first <= day <= last:
            continue
        title = str(show.name)
        # A Cablecast site carries every body's meetings and its shows too, so a title must
        # name one of the source's bodies; a show that names none is not a meeting of theirs.
        body = match_body(title, source.bodies, listers.city)
        if not body:
            continue
        found.append(
            Found(
                body,
                day,
                title,
                source.id,
                str(show.show_id),
                cablecast_host=source.host,
            )
        )
    return found


NO_MEDIA = "the source lists no playable media for this meeting"


def _video_source(source: Source, first: date, last: date, listers: Listers) -> list[Found]:
    """Meetings a CivicClerk, eScribe or Vimeo listing names, with their direct media."""
    lister = getattr(listers, source.kind)
    found: list[Found] = []
    for video in lister(source.tenant, first, last):
        title = str(video.title)
        posted = _day(video.published)
        # A Vimeo item is posted after its meeting, so the title's day wins when it has one.
        day = title_day(title) or posted
        in_days = any(d is not None and first <= d <= last for d in (day, posted))
        if day is None or not in_days:
            continue
        body = match_body(title, source.bodies, listers.city)
        if not body and source.kind == "civicclerk":
            # CivicClerk's event category is the body; Erie's titles name it too.
            body = match_body(str(video.channel_id), source.bodies, listers.city)
        if not body:
            # The tenant carries every body's meetings; one the source does not cover is not
            # its meeting, as for a Cablecast site's shows.
            continue
        if body in source.documents_only_bodies:
            continue
        problem = getattr(video, "problem", "")
        if problem and "cancel" not in title.lower():
            listers.problems.append(f"{title} on {day}: {problem}")
            continue
        if "cancel" in title.lower():
            reason = "the meeting was cancelled"
        elif not video.media_url:
            reason = NO_MEDIA
        else:
            # No caption file is not a skip: the run transcribes the media's audio.
            reason = ""
        found.append(
            Found(
                body,
                day,
                title,
                source.id,
                f"{source.kind}-{source.tenant}-{video.video_id}",
                media_url=str(video.media_url or ""),
                captions_url=str(video.captions_url or ""),
                reason=reason,
                video_url=str(getattr(video, "video_url", None) or ""),
                fresh_links=getattr(video, "fresh_links", None),
            )
        )
    return found


NO_VIDEO = "only the meeting's documents are listed; no source lists its video"


def _listed(source: Source, first: date, last: date, listers: Listers) -> list[Found]:
    """One meeting per body and day the source has documents for."""
    days: dict[tuple[str, date], list[Any]] = {}
    for doc in listers.documents(source, first, last):  # type: ignore[misc]
        days.setdefault((doc.body, doc.day), []).append(doc)
    found: list[Found] = []
    for (body, day), docs in days.items():
        documents = partial(listers.read_documents, docs) if listers.read_documents else None
        title = next((d.title for d in docs if d.title), f"{body} {day.isoformat()}")
        found.append(Found(body, day, title, source.id, documents=documents, reason=NO_VIDEO))
    return found


def _chain(*fetches: Callable[[], tuple[dict[str, Any], list[str]]] | None) -> Any:
    """One documents fetch that runs each of ``fetches`` and keeps all their documents."""
    present = [f for f in fetches if f is not None]
    if len(present) < 2:
        return present[0] if present else None

    def fetch() -> tuple[dict[str, Any], list[str]]:
        documents: list[Any] = []
        lines: list[str] = []
        for one in present:
            data, more = one()
            documents += data.get("documents") or []
            lines += more
        return {"format": 1, "documents": documents}, lines

    return fetch


READERS = {
    "primegov": _primegov,
    "youtube": _youtube,
    "granicus": _granicus,
    "cablecast": _cablecast,
}
LISTED_KINDS = ("laserfiche", "civicplus", "civicclerk", "escribe", "civicweb", "webpage", "gdrive")
#: The kinds whose listing also names meetings with a direct media address.
VIDEO_KINDS = ("civicclerk", "escribe", "vimeo")


def _no_body_reason(title: str, city_bodies: Sequence[str], city: str) -> str:
    """Why a video names no body, saying which bodies it could be when it is ambiguous."""
    near = ambiguous_body(title, city_bodies, city)
    if near:
        return f"the title does not say which body it is: {' or '.join(near)}"
    return f"the title names no body this source covers ({body_name(title)})"


def _city_body(meeting: Found, city_bodies: Sequence[str], last: date, city: str = "") -> Found:
    """A channel video whose title names a body another of the city's sources lists."""
    if meeting.body:
        return meeting
    body = match_body(meeting.title, city_bodies, city)
    if not body:
        return meeting
    return replace(meeting, body=body, reason=_day_reason(meeting.title, last))


_DATE_WORD = re.compile(
    r"\d+|jan(uary)?|feb(ruary)?|mar(ch)?|apr(il)?|may|june?|july?|aug(ust)?"
    r"|sept?(ember)?|oct(ober)?|nov(ember)?|dec(ember)?"
)


def meeting_name(title: str, city: str = "") -> str:
    """A title without its date, the city, a short name in parentheses or "Meeting":
    "Historic Preservation Commission Nov. 5, 2026 Meeting" -> "historic preservation commission".
    A session's kind stays ("city council regular session", "city council study session")."""
    text = f" {_fold(re.sub(r'\([^)]*\)', ' ', title))} "
    if city:
        text = text.replace(f" {_fold(city)} ", " ")
    text = re.sub(r" part (\d+)(?= )", r" part\1", text)  # "Part 2" is another video
    words = [w for w in text.split() if w != "meeting" and not _DATE_WORD.fullmatch(w)]
    return " ".join(words)


def meeting_words(title: str, city: str) -> list[str]:
    """The name's core words with "regular" taken out: "Regular" is the default sitting, not
    a second kind of meeting, so "Town Council Meeting" and "Town Council Regular Meeting
    10/26/26" are one meeting. A title that names another kind as well ("Regular Session",
    "Study Session", "Special Meeting") keeps that word, so the sessions stay apart."""
    words = _core(meeting_name(title, city), city)
    return [w for w in words if w != "regular"]


def is_channel_upload(meeting: Found) -> bool:
    """A channel's own upload, with no portal's media, agenda or archive behind it."""
    return not (
        meeting.media_url or meeting.agenda or meeting.granicus_host or meeting.cablecast_host
    )


def _join_portal_documents(by_key: dict[str, Found], city: str) -> None:
    """A portal meeting with no video gives its agenda and documents to the video meeting of the
    same body, same day and same ``meeting_words``, and does not stay as its own "not run" entry.

    A portal often lists the agenda and packet of a meeting whose video the channel carries, but
    no link between them (Boulder, Nov 12 2026: "City Council Special Meeting"). The name's core
    words keep the day's sessions apart ("Study Session" vs "Regular", "Part 1" vs "Part 2"). If
    two videos could be the same meeting, neither is guessed at: the portal entry stays as it was.
    A cancelled portal meeting gives nothing to a video.
    """
    videos = {
        key: meeting
        for key, meeting in by_key.items()
        if meeting.video and not meeting.reason and meeting.body
    }
    for key, portal in list(by_key.items()):
        if portal.video or portal.reason != PORTAL_NO_VIDEO or not portal.body:
            continue
        words = " ".join(meeting_words(portal.title, city))
        matches = [
            (video_key, video)
            for video_key, video in videos.items()
            if video.body == portal.body
            and video.day == portal.day
            and " ".join(meeting_words(video.title, city)) == words
        ]
        if len(matches) != 1:
            continue
        video_key, video = matches[0]
        joined = replace(
            video,
            agenda=video.agenda or portal.agenda,
            documents=_chain(video.documents, portal.documents),
        )
        by_key[video_key] = joined
        # Two portal entries can match one video. The next join must chain onto the records
        # this one just added, not onto the snapshot taken before the loop.
        videos[video_key] = joined
        del by_key[key]


def same_meeting(meeting: Found, city: str) -> tuple[str, date, str]:
    """Two videos with the same value are one meeting. By the name's core words, so "Arts in Public
    Places Commission - October 15" and "Art in Public Places Board Meeting, Oct. 15" are one."""
    return meeting.body, meeting.day, " ".join(meeting_words(meeting.title, city))


#: How the reason of a meeting that another video stands for begins.
ANOTHER_VIDEO = "another video of this meeting"


def _one_video_per_meeting(by_key: dict[str, Found], city: str) -> None:
    """Two videos of one meeting (the portal's link and the channel's upload, or two uploads)
    would make two episodes of it. The portal meeting runs before a channel video, whatever
    order the sources were read in."""
    kept: dict[tuple[str, date, str], Found] = {}
    for key, meeting in list(by_key.items()):
        if meeting.reason or not meeting.body or not meeting.video:
            continue
        same = same_meeting(meeting, city)
        first = kept.setdefault(same, meeting)
        if first is meeting:
            continue
        if is_channel_upload(first) and not is_channel_upload(meeting):
            kept[same] = meeting
            by_key[first.key] = replace(first, reason=f"{ANOTHER_VIDEO} runs ({meeting.video})")
            # The preferred video keeps the records already joined to the dropped upload
            # (a portal meeting with no video may have given them to it). `kept` must point at
            # the updated meeting too, so a third upload is compared with the records.
            updated = replace(
                meeting,
                agenda=meeting.agenda or first.agenda,
                documents=_chain(meeting.documents, first.documents),
            )
            by_key[meeting.key] = updated
            kept[same] = updated
            continue
        reason = f"{ANOTHER_VIDEO} runs ({first.video})"
        by_key[key] = replace(meeting, reason=reason)


def _month_title_needs_lookback(
    source: Source,
    videos: Sequence[Any],
    first: date,
    last: date,
    city_bodies: Sequence[str],
    listers: Listers,
) -> bool:
    """Whether a video in the run names a month and year and no day, and so needs its month
    fetched whole. Only such a video widens the lookback; every other run keeps two days."""
    for video in videos:
        title = str(video.title)
        posted = _day(video.published)
        if posted is None or not first <= posted <= last:
            continue
        if title_day(title) is not None or _month_year(title) is None:
            continue
        if match_body(title, city_bodies, listers.city) or _only_body(title, source, listers):
            return True
    return False


def find_meetings(
    sources: Sequence[Source], first: date, last: date, listers: Listers
) -> tuple[list[Found], list[str]]:
    """Every meeting from ``first`` to ``last``, oldest first, and one line per source, or part
    of one, that could not be read."""
    by_key: dict[str, Found] = {}
    problems: list[str] = []
    listed: list[Found] = []
    city_bodies = sorted({b for s in sources for b in s.bodies})
    # The channel feeds are read first, so a month title can widen the lookback before the
    # listings are fetched. Without a month title the normal two days are used, and a weekly
    # run does not fetch two months of documents.
    youtube_reads: dict[int, Sequence[Any]] = {}
    youtube_errors: dict[int, Exception] = {}
    lookback = _JOIN_LOOKBACK
    if listers.youtube is not None:
        for index, source in enumerate(sources):
            if source.kind != "youtube":
                continue
            try:
                videos = listers.youtube(source.channel_id)
            except Exception as exc:  # noqa: BLE001 - reported where the source is read
                youtube_errors[index] = exc
                continue
            youtube_reads[index] = videos
            if _month_title_needs_lookback(source, videos, first, last, city_bodies, listers):
                lookback = _MONTH_LOOKBACK
    # PrimeGov meetings from before the window are month-title join candidates only. They are
    # kept apart, never in ``by_key``, so a lookback meeting can never take a video's key, join
    # another video, or be dropped after blocking one.
    early: list[Found] = []
    for index, source in enumerate(sources):
        readers: list[tuple[str, Any]] = []
        if source.kind in LISTED_KINDS:
            readers.append(("documents", _listed))
        if source.kind in VIDEO_KINDS:
            readers.append((source.kind, _video_source))
        if not readers:
            readers.append((source.kind, READERS.get(source.kind)))
        ready = [
            (lister, reader)
            for lister, reader in readers
            if reader is not None and getattr(listers, lister, None) is not None
        ]
        if not ready:
            problems.append(f"{source.id}: no reader for {source.kind} sources")
            continue
        for _lister, reader in ready:
            # A listed source is read from the lookback day, so a dateless video can join a
            # meeting before the window. PrimeGov is too, but only when a month title widens the
            # lookback: with none, it is read from ``first`` as before. A PrimeGov meeting before
            # ``first`` is only a month candidate, kept out of the run unless a month title joins
            # a video to it.
            fetch_first = first
            if reader is _listed or (reader is _primegov and lookback == _MONTH_LOOKBACK):
                fetch_first = first - lookback
            known = len(listers.partial)
            try:
                if reader is _youtube:
                    if index in youtube_errors:
                        raise youtube_errors[index]
                    meetings = _youtube(
                        source, fetch_first, last, listers, videos=youtube_reads.get(index)
                    )
                elif reader is _primegov:
                    meetings = _primegov(source, fetch_first, last, listers, run_first=first)
                else:
                    meetings = reader(source, fetch_first, last, listers)
            except Exception as exc:  # noqa: BLE001 - one broken source must not stop the others
                problems.append(f"{source.id}: {exc}")
                continue
            finally:
                problems += [f"{source.id}: {problem}" for problem in listers.problems]
                listers.problems.clear()
                listers.partial[known:] = [f"{source.id}: {p}" for p in listers.partial[known:]]
            if reader is _listed:
                listed += meetings
                continue
            if reader is _primegov:
                # A cancelled meeting has no video to join, so it is not a candidate.
                early += [
                    meeting
                    for meeting in meetings
                    if meeting.day < first and meeting.reason in ("", PORTAL_NO_VIDEO)
                ]
                meetings = [meeting for meeting in meetings if meeting.day >= first]
            if source.kind == "youtube":
                meetings = [_city_body(m, city_bodies, last, listers.city) for m in meetings]
                # A title that names no body but could equally name two of the city's bodies says
                # so, instead of being guessed at.
                meetings = [
                    replace(m, reason=_no_body_reason(m.title, city_bodies, listers.city))
                    if not m.body
                    else m
                    for m in meetings
                ]
                # A video that names no body and does not read as a meeting is not one: a news
                # show, a press conference, a parade.
                meetings = [m for m in meetings if m.body or listers.classifier.is_meeting(m.title)]
            for meeting in meetings:
                held = by_key.get(meeting.key)
                if held is None:
                    by_key[meeting.key] = meeting
                elif held.agenda is None and meeting.agenda is not None:
                    by_key[meeting.key] = replace(
                        held, agenda=meeting.agenda, documents=held.documents or meeting.documents
                    )
                elif held.reason and not meeting.reason:
                    by_key[meeting.key] = replace(
                        meeting,
                        agenda=meeting.agenda or held.agenda,
                        documents=meeting.documents or held.documents,
                    )
                elif held.documents is None and meeting.documents is not None:
                    by_key[meeting.key] = replace(held, documents=meeting.documents)
    joined = _join_dateless_youtube(by_key, listed, early, first - lookback, problems)
    _join_portal_documents(by_key, listers.city)
    _one_video_per_meeting(by_key, listers.city)
    # Documents go with the body's video meeting that day; a day with none is its own entry.
    for meeting in listed:
        same = [
            key
            for key, held in by_key.items()
            if held.body == meeting.body and held.day == meeting.day and held.reason != NO_VIDEO
        ]
        if same:
            for key in same:
                if meeting.day < first and key not in joined:
                    continue
                held = by_key[key]
                by_key[key] = replace(held, documents=_chain(held.documents, meeting.documents))
            continue
        if meeting.day < first:
            continue
        key = f"documents:{meeting.body}:{meeting.day.isoformat()}"
        held = by_key.get(key)
        if held is None:
            by_key[key] = meeting
        else:
            by_key[key] = replace(held, documents=_chain(held.documents, meeting.documents))
    return sorted(by_key.values(), key=lambda m: (m.day, m.body, m.key)), problems


def _channel_of(sources: Sequence[Source], video: str, body: str) -> str:
    """The channel a video from an earlier run belongs to: the one that corrects it, else the one
    that lists its body, else the city's first channel. "" when the city has none."""
    channels = [s for s in sources if s.kind == "youtube"]
    for source in channels:
        if any(one.video_id == video for one in source.meeting_corrections):
            return source.channel_id
    for source in channels:
        if body in source.bodies:
            return source.channel_id
    return channels[0].channel_id if channels else ""


def _with_earlier_videos(
    list_videos: Callable[[str], Sequence[Any]], earlier: Mapping[str, Sequence[Any]]
) -> Callable[[str], Sequence[Any]]:
    """A channel lister that adds the ``earlier`` videos the feed no longer holds."""

    def videos(channel_id: str) -> Sequence[Any]:
        feed = list(list_videos(channel_id))
        held = {str(video.video_id) for video in feed}
        return feed + [v for v in earlier.get(channel_id, ()) if v.video_id not in held]

    return videos


def find_again(
    sources: Sequence[Source],
    owed: Mapping[str, Mapping[str, Any]],
    last: date,
    listers: Listers,
    entries: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[list[Found], list[str]]:
    """The meetings earlier runs left unfinished, listed again, and the sources' problems.

    ``owed`` is meeting key -> its ``weekly-state.json`` entry (title, body, day). The sources are
    read back to the oldest one's day, and only the owed keys and the other videos of their
    meetings come back, so an old meeting no run ever took up is never started. A channel's public
    feed holds its 15 newest videos, so a video it dropped is listed from what the state holds:
    ``entries``, the whole state, also names the videos put behind an owed one.
    """
    days = {key: day for key, entry in owed.items() if (day := _day(entry.get("day")))}
    if not days:
        return [], []
    owed_days = {(owed[key].get("body"), day) for key, day in days.items()}
    behind = {
        key: entry
        for key, entry in (entries or {}).items()
        if str(entry.get("error") or "").startswith(ANOTHER_VIDEO)
        and (entry.get("body"), _day(entry.get("day"))) in owed_days
    }
    saved = {**behind, **owed}
    days = {key: day for key, entry in saved.items() if (day := _day(entry.get("day")))}
    earlier: dict[str, list[Any]] = {}
    for key, day in days.items():
        video = key.removeprefix("youtube:")
        if video == key:
            continue
        channel = _channel_of(sources, video, str(saved[key].get("body") or ""))
        title = str(saved[key].get("title") or "")
        row = SimpleNamespace(video_id=video, title=title, published=day)
        earlier.setdefault(channel, []).append(row)
    if listers.youtube is not None:
        listers = replace(listers, youtube=_with_earlier_videos(listers.youtube, earlier))
    found, problems = find_meetings(sources, min(days.values()), last, listers)
    # A title with no day got its day from another source's listing on the earlier run.
    found = [
        replace(meeting, day=days[meeting.key], reason="")
        if meeting.reason == NO_MEETING_DAY and meeting.body and meeting.key in days
        else meeting
        for meeting in found
    ]
    owed_videos = {
        same_meeting(meeting, listers.city)
        for meeting in found
        if meeting.key in owed and meeting.video
    }

    def is_other_video(meeting: Found) -> bool:
        runs = not meeting.reason or meeting.reason.startswith(ANOTHER_VIDEO)
        return bool(meeting.video) and runs and same_meeting(meeting, listers.city) in owed_videos

    return [m for m in found if m.key in owed or is_other_video(m)], problems
