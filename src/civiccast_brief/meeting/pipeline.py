"""Run the Phase 4 stages for one meeting (YouTube, Granicus or Cablecast) and write each stage's file.

out/raw/                caption file and yt-dlp's info file
out/transcript.json     normalized caption lines, with speaker labels
out/speakers.json       turns, roll-call decisions and the diarization status
out/audio/              the meeting audio (only with diarize=True)
out/diarization.json    the diarizer's voice spans (only with diarize=True)
out/draft.json          the model's draft items per window (with receipts)
out/draft-answers/      the model's raw answer per window
out/judge.json          the claim judge's verdict on every claim that passed the code checks
out/recap.json          the verified recap (Phase 2 recap format)
out/verify-report.json  every dropped draft item and its reason (judge drops included)
out/summary.json        the numbers for the run
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from civiccast_brief.meeting import cablecast as cablecast_mod
from civiccast_brief.meeting import diarize as diarize_mod
from civiccast_brief.meeting import direct as direct_mod
from civiccast_brief.meeting import granicus as granicus_mod
from civiccast_brief.meeting import transcript as transcript_mod
from civiccast_brief.meeting.agenda import document_vocabulary, load_agenda
from civiccast_brief.meeting.capture import (
    RecordedVideoWithoutCaptions,
    caption_origin,
    capture_captions,
)
from civiccast_brief.meeting.judge import judge as judge_claims
from civiccast_brief.meeting.recap import (
    DEFAULT_WINDOW_S,
    WindowDraft,
    build_prompt,
    draft_window,
    split_window,
    windows,
)
from civiccast_brief.meeting.roster import load_roster
from civiccast_brief.meeting.speakers import (
    PrintedNames,
    apply_turns,
    label_recognitions,
    label_roll_call,
    label_voices,
    speakers_report,
    split_turns,
)
from civiccast_brief.meeting.verify import TranscriptIndex, verify
from civiccast_brief.models import ModelCallError, ModelCallTimeout
from civiccast_brief.script import llm
from civiccast_brief.script.recap import (
    DEFAULT_VIDEO_PLACE,
    GRANICUS_VIDEO_PLACE,
    Claim,
    Recap,
    save_recap,
    with_official_source,
)

Complete = Callable[[str], tuple[str, Any]]

#: The source `capture` text for a meeting transcribed on this machine, whichever source listed it.
TRANSCRIBED_CAPTURE = (
    "this machine's speech program (civiccast_brief.speech), from the source's "
    "media audio; the source lists no captions"
)


class PipelineError(RuntimeError):
    """A stage cannot continue (for example, no meeting date can be read)."""


class IncompleteRecapError(PipelineError):
    """One or more time windows still lack a usable model response."""


def _write(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def run(
    video_id: str,
    out_dir: Path,
    *,
    ytdlp_python: str | None = None,
    roster_path: Path | None = None,
    agenda_path: Path | None = None,
    documents_path: Path | None = None,
    window_s: float = DEFAULT_WINDOW_S,
    model: str = llm.DEFAULT_MODEL,
    reuse_draft: bool = False,
    diarize: bool = False,
    transcribe_youtube: bool = False,
    transcribe_uncaptioned: bool = False,
    granicus_host: str | None = None,
    granicus_view_id: int | None = None,
    cablecast_host: str | None = None,
    media_url: str | None = None,
    direct_video_url: str | None = None,
    captions_url: str | None = None,
    title: str | None = None,
    meeting_date: str | None = None,
    complete: Complete | None = None,
    judge_complete: Complete | None = None,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    """``video_id`` is the YouTube video id, or with ``granicus_host`` the Granicus clip id, with
    ``cablecast_host`` the Cablecast show id, or with ``media_url`` the meeting's own id. A
    ``media_url`` meeting reads the source's public caption file at ``captions_url``, or
    transcribes its audio on this machine when the source lists no captions; ``title`` is the
    listing's title, used when the command cannot read one.
    ``transcribe_youtube`` opts one public recording into the same local speech program when
    YouTube lists no English caption track and the transcript panel yields none.
    ``transcribe_uncaptioned``, the weekly run's own, does so only for a video posted a week or
    more ago that YouTube confirms has no captions.

    ``complete`` writes the recap drafts and ``judge_complete`` judges the claims; each falls
    back to the Ollama ``model``. ``models.complete_for`` makes them from the city's picks.

    ``documents_path`` is the meeting's documents.json (packet and minutes text). With it, and
    the agenda, a voice that introduces itself by a name those documents print is named.
    ``meeting_date`` supplies a known date when a YouTube title has none.
    """
    if roster_path is None:
        raise PipelineError("a run needs the city's roster file (--roster, or --city)")
    if transcribe_youtube and (granicus_host or cablecast_host or media_url or captions_url):
        raise PipelineError("--transcribe-youtube requires a YouTube video id")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    raw_dir = out / "raw"

    fetch_audio: Callable[[Path], Path]
    youtube_channel_id = ""
    if granicus_host:
        if granicus_view_id is None:
            raise PipelineError("a Granicus run needs the publisher view id")
        log(f"[{video_id}] capture: Granicus {granicus_host} clip {video_id}")
        try:
            gcap = granicus_mod.capture(granicus_host, granicus_view_id, int(video_id), raw_dir)
        except granicus_mod.GranicusError as exc:
            raise PipelineError(str(exc)) from exc
        title = gcap.clip.name
        meeting_date = gcap.clip.date
        items = gcap.items
        caption_kind = "local_speech_to_text" if gcap.transcribed else "granicus_captions"
        source = {
            "platform": "granicus",
            "host": granicus_host,
            "view_id": granicus_view_id,
            "clip_id": int(video_id),
            "video_url": gcap.video_url,
            "caption_kind": caption_kind,
            "caption_file": gcap.caption_file.name,
            "caption_download_reused": gcap.caption_reused,
            "capture": (
                TRANSCRIBED_CAPTURE
                if gcap.transcribed
                else "the city's Granicus caption file (videos/<clip>/captions.vtt)"
            ),
        }
        video_id = gcap.meeting_id

        def fetch_audio(audio_dir: Path) -> Path:
            return granicus_mod.fetch_audio(gcap, audio_dir)

    elif cablecast_host:
        log(f"[{video_id}] capture: Cablecast {cablecast_host} show {video_id}")
        try:
            ccap = cablecast_mod.capture(cablecast_host, int(video_id), raw_dir)
        except cablecast_mod.CablecastError as exc:
            raise PipelineError(str(exc)) from exc
        title = ccap.show.name
        meeting_date = ccap.show.date
        items = ccap.items
        caption_kind = "local_speech_to_text" if ccap.transcribed else "cablecast_captions"
        source = {
            "platform": "cablecast",
            "host": cablecast_host,
            "show_id": int(video_id),
            "vod_id": ccap.show.vod_id,
            "video_url": ccap.video_url,
            "caption_kind": caption_kind,
            "caption_file": ccap.caption_file.name,
            "caption_download_reused": ccap.caption_reused,
            "capture": (
                TRANSCRIBED_CAPTURE
                if ccap.transcribed
                else "the city's Cablecast caption segments (vod.m3u8 subtitles), joined"
            ),
        }
        video_id = ccap.meeting_id

        def fetch_audio(audio_dir: Path) -> Path:
            return cablecast_mod.fetch_audio(ccap, audio_dir)

    elif media_url:
        log(f"[{video_id}] capture: direct media {media_url}")
        try:
            dcap = direct_mod.capture(media_url, captions_url, raw_dir, meeting_id=video_id)
        except direct_mod.DirectError as exc:
            raise PipelineError(str(exc)) from exc
        title = title or video_id
        if meeting_date is None:
            found = transcript_mod.meeting_date_from_title(title)
            if found is None:
                raise PipelineError(f"no meeting date for {title!r} (pass --meeting-date)")
            meeting_date = found
        items = dcap.items
        caption_kind = "local_speech_to_text" if dcap.transcribed else "supplied_captions"
        source = {
            "platform": "direct",
            "media_url": media_url,
            **({"video_url": direct_video_url} if direct_video_url else {}),
            "captions_url": captions_url or "",
            "caption_kind": caption_kind,
            "caption_file": dcap.caption_file.name,
            "caption_download_reused": dcap.caption_reused,
            "capture": (
                TRANSCRIBED_CAPTURE
                if dcap.transcribed
                else "the source's own public caption file (WebVTT)"
            ),
        }

        def fetch_audio(audio_dir: Path) -> Path:
            return direct_mod.fetch_audio(media_url, audio_dir, video_id)

    else:
        log(f"[{video_id}] capture: caption command")
        youtube_id = video_id
        video_url = f"https://www.youtube.com/watch?v={youtube_id}"
        expected_seconds: float | None = None
        speech_provenance: dict[str, str] = {}

        def fetch_audio(audio_dir: Path) -> Path:
            if expected_seconds is None:
                return diarize_mod.fetch_audio(youtube_id, audio_dir, python=ytdlp_python)
            return diarize_mod.fetch_audio(
                youtube_id, audio_dir, python=ytdlp_python, expected_seconds=expected_seconds
            )

        try:
            capture = capture_captions(
                youtube_id,
                raw_dir,
                python=ytdlp_python,
                allow_local_transcription=transcribe_youtube,
                transcribe_uncaptioned=transcribe_uncaptioned,
            )
        except RecordedVideoWithoutCaptions as exc:
            log(f"[{youtube_id}] capture: local speech transcription of the YouTube audio")
            youtube_channel_id = str(exc.info.get("channel_id") or "")
            expected_seconds = float(exc.info["duration"])
            try:
                local = direct_mod.transcribe(
                    video_url,
                    raw_dir / "youtube-local" / youtube_id,
                    youtube_id,
                    audio=fetch_audio(out / "audio"),
                )
            except (diarize_mod.DiarizeError, direct_mod.DirectError) as error:
                raise PipelineError(str(error)) from error
            title = title or str(exc.info.get("title") or "")
            items = local.items
            caption_kind = "local_speech_to_text"
            caption_file = local.caption_file.resolve().relative_to(raw_dir.resolve()).as_posix()
            caption_reused = local.caption_reused
            # A recovered transcript can be produced on an operator's transcription host.
            # The retained transcript identifies its engine and model when available.
            capture_method = "local speech transcription of the source recording"
            speech_record = json.loads(local.caption_file.read_bytes())
            if isinstance(speech_record.get("engine"), str):
                speech_provenance["speech_engine"] = speech_record["engine"]
            model = speech_record.get("metadata")
            if isinstance(model, dict):
                for key in ("model", "model_sha256", "audio_sha256"):
                    if isinstance(model.get(key), str):
                        speech_provenance[key] = model[key]
        else:
            youtube_channel_id = str(capture.info.get("channel_id") or "")
            title = title or str(capture.info.get("title") or "")
            items = capture.segments
            caption_kind = caption_origin(raw_dir, video_id)["kind"]
            caption_file = capture.caption_file.name
            caption_reused = capture.caption_reused
            capture_method = (
                "caption command (civiccast_brief.record.capture.command, copied from "
                "TownRecord); srv3 parsed by civiccast_brief.record.captions.parse"
            )
        found = meeting_date or transcript_mod.meeting_date_from_title(title)
        if found is None:
            raise PipelineError(f"no meeting date in the title {title!r}")
        meeting_date = found
        source = {
            "platform": "youtube",
            "video_id": video_id,
            "video_url": video_url,
            "caption_kind": caption_kind,
            "caption_file": caption_file,
            "caption_download_reused": caption_reused,
            "capture": capture_method,
            **speech_provenance,
        }

    segments = transcript_mod.segments_from_capture(items)

    roster = load_roster(roster_path)
    agenda = load_agenda(agenda_path)
    agenda_text = agenda.text if agenda else None
    printed = None
    if documents_path is not None:
        printed = PrintedNames.load(documents_path, agenda_text)
    elif agenda_text:
        printed = PrintedNames.from_documents(None, agenda_text)
    turns = split_turns(segments)
    roll_call = label_roll_call(turns, roster)
    recognitions = label_recognitions(segments, turns, roster)
    apply_turns(segments, turns)
    diarization = _diarize(video_id, out, segments, diarize, fetch_audio, log)
    voices = (
        label_voices(segments, turns, recognitions["recognitions"], roster, printed)
        if diarization.get("status") == "run"
        else None
    )
    speakers = speakers_report(
        video_id, segments, turns, roll_call, diarization, recognitions, voices
    )
    speakers["roster"] = {
        "file": str(roster_path),
        "city": roster.city,
        "body": roster.body,
        "sources": list(roster.sources),
    }
    speakers["documents"] = {
        "file": str(documents_path) if documents_path else None,
        "agenda": str(agenda_path) if agenda else None,
        "pages": len(printed.pages) if printed else 0,
    }
    _write(
        out / "transcript.json",
        transcript_mod.to_json(
            segments, video_id=video_id, title=title, meeting_date=meeting_date, source=source
        ),
    )
    _write(out / "speakers.json", speakers)
    log(
        f"[{video_id}] speakers: {speakers['counts']['named_segments']} of "
        f"{speakers['counts']['segments']} caption lines named"
    )

    vocabulary = (agenda.vocabulary if agenda else frozenset()) | document_vocabulary(
        documents_path
    )
    index = TranscriptIndex(segments)
    cut = windows(segments, window_s)
    drafts = _drafts(
        out=out,
        cut=cut,
        segments=segments,
        turns=turns,
        roster=roster,
        agenda_text=agenda.excerpt() if agenda else "",
        title=title,
        meeting_date=meeting_date,
        model=model,
        reuse=reuse_draft,
        complete=complete,
        log=log,
        video_id=video_id,
    )

    title_of: list[str | None] = [None] * len(segments)
    for turn in turns:
        for position in range(turn.first, turn.last + 1):
            title_of[position] = turn.title

    items: list[dict[str, Any]] = []
    for draft in drafts:
        items.extend(draft["items"])
    claims, verify_report = verify(
        items,
        index,
        segments,
        roster,
        vocabulary,
        speaker_at=lambda position: segments[position].speaker,
        title_at=lambda position: title_of[position],
    )
    checked_count = len(claims)
    claims = _judged(
        claims,
        verify_report,
        out=out,
        complete=judge_complete or complete or (lambda prompt: llm.chat(prompt, model=model)),
        log=lambda line: log(f"[{video_id}] {line}"),
        # The official spellings the judge may accept or repair: the agenda and documents'
        # terms, and the roster's full names (a roll call says "Council Member Miller").
        terms=[*sorted(vocabulary), *(m.name for m in roster.members)][:200],
        nearby_text=index.nearby_text,
    )
    recap = with_official_source(
        Recap(
            city=roster.city,
            body=roster.body,
            meeting_date=meeting_date,
            video_id=video_id,
            claims=tuple(claims),
            video_place=GRANICUS_VIDEO_PLACE
            if granicus_host or cablecast_host or direct_video_url
            else DEFAULT_VIDEO_PLACE,
            media_url=media_url,
            video_url=direct_video_url,
        ),
        youtube_channel_id=youtube_channel_id,
    )
    save_recap(recap, out / "recap.json")
    verify_report["agenda_source"] = agenda.source if agenda else None
    verify_report["agenda_terms"] = len(vocabulary)
    verify_report["windows"] = [
        {k: d[k] for k in ("window", "start", "end", "items", "error")} for d in drafts
    ]
    for entry in verify_report["windows"]:
        entry["items"] = len(entry["items"])
    _write(out / "verify-report.json", verify_report)

    summary = {
        "video_id": video_id,
        "title": title,
        "meeting_date": meeting_date,
        "caption_kind": caption_kind,
        "diarization": speakers["diarization"]["status"],
        "voices": speakers["diarization"].get("voices"),
        "segments": speakers["counts"]["segments"],
        "named_segments": speakers["counts"]["named_segments"],
        "named_percent": speakers["counts"]["named_percent"],
        "title_only_segments": speakers["counts"]["title_only_segments"],
        "unknown_segments": speakers["counts"]["unknown_segments"],
        "turns": speakers["counts"]["turns"],
        "windows": len(cut),
        "windows_with_error": sum(1 for d in drafts if d["error"]),
        "claims_before_verification": len(items),
        "claims_after_code_checks": checked_count,
        "claims_after_verification": len(claims),
        "claims_dropped_by_judge": checked_count - len(claims),
        "agenda_source": agenda.source if agenda else None,
        "model": model,
    }
    _write(out / "summary.json", summary)
    log(f"[{video_id}] recap: {len(items)} draft items, {len(claims)} kept after verification")
    return summary


def _diarize(
    video_id: str,
    out: Path,
    segments: list[transcript_mod.Segment],
    requested: bool,
    fetch_audio: Callable[[Path], Path],
    log: Callable[[str], None],
) -> dict[str, Any]:
    """Put voice labels on the caption lines. A failed run is recorded, not hidden, and the
    meeting goes on without voices: names never depend on diarization."""
    if not requested:
        return diarize_mod.not_run("diarization was not requested for this run (use --diarize)")
    try:
        log(f"[{video_id}] diarize: audio")
        audio = fetch_audio(out / "audio")
        log(f"[{video_id}] diarize: voices")
        data = diarize_mod.run_diarization(audio, out / "diarization.json")
    except (
        diarize_mod.DiarizeError,
        granicus_mod.GranicusError,
        cablecast_mod.CablecastError,
        direct_mod.DirectError,
    ) as exc:
        log(f"[{video_id}] diarize FAILED: {exc}")
        return {"status": "failed", "reason": str(exc)}
    counts = diarize_mod.assign_voices(segments, diarize_mod.spans_from(data))
    log(f"[{video_id}] diarize: {counts['voices']} voices")
    return {
        "status": "run",
        "model": data.get("model"),
        "device": data.get("device"),
        "seconds": data.get("seconds"),
        "file": "diarization.json",
        **counts,
    }


def _judged(
    claims: list[Claim],
    verify_report: dict[str, Any],
    *,
    out: Path,
    complete: Complete,
    log: Callable[[str], None],
    terms: list[str] | tuple[str, ...] = (),
    nearby_text: Callable[[Claim], str] | None = None,
) -> list[Claim]:
    """Run the claim judge, write judge.json, add its drops to the report, renumber the rest."""
    judgments, calls = judge_claims(claims, complete, log=log, terms=terms, nearby_text=nearby_text)
    _write(
        out / "judge.json",
        {"claims": [j.to_json() for j in judgments], "calls": calls},
    )
    kept: list[Claim] = []
    for judgment in judgments:
        if judgment.kept:
            kept.append(judgment.claim)
            continue
        reason = f"the judge found the quote does not carry the claim ({judgment.verdict})"
        verify_report["dropped_items"].append(
            {
                "draft_index": None,
                "claim_id_before_judge": judgment.claim.id,
                "text": judgment.claim.text,
                "reason": f"{reason}: {judgment.reason}",
            }
        )
        verify_report["drop_reasons"][reason] = verify_report["drop_reasons"].get(reason, 0) + 1
    verify_report["dropped"] = len(verify_report["dropped_items"])
    verify_report["kept"] = len(kept)
    verify_report["judge"] = {
        "checked": len(judgments),
        "kept": len(kept),
        "verdicts": {
            verdict: sum(1 for j in judgments if j.verdict == verdict)
            for verdict in sorted({j.verdict for j in judgments})
        },
        "failed_calls": sum(1 for c in calls if "error" in c),
    }
    return [replace(claim, id=f"c{number:02d}") for number, claim in enumerate(kept, start=1)]


def _drafts(
    *,
    out: Path,
    cut: list,
    segments: list,
    turns: list,
    roster: Any,
    agenda_text: str,
    title: str,
    meeting_date: str,
    model: str,
    reuse: bool,
    complete: Complete | None,
    log: Callable[[str], None],
    video_id: str,
) -> list[dict[str, Any]]:
    """Model drafts for every window, from draft.json when reuse is asked for and it exists."""
    draft_file = out / "draft.json"
    cached: dict[int, list[dict[str, Any]]] = {}
    if reuse and draft_file.exists():
        previous = json.loads(draft_file.read_text(encoding="utf-8"))
        if previous.get("model") == model:
            for entry in previous["windows"]:
                cached.setdefault(entry["window"], []).append(entry)

    call: Complete = complete or (lambda prompt: llm.chat(prompt, model=model))
    answers = out / "draft-answers"
    answers.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []

    def prompt_for(window):
        return build_prompt(
            title=title,
            meeting_date=meeting_date,
            part=window.index,
            parts=len(cut),
            window=window,
            segments=segments,
            turns=turns,
            roster=roster,
            agenda_text=agenda_text,
        )

    def run_one(window, prompt, suffix: str, *, retry_empty: bool = True) -> list[dict[str, Any]]:
        log(
            f"[{video_id}] recap part {window.index}/{len(cut)}{suffix} "
            f"({transcript_mod.hms(window.start)} to {transcript_mod.hms(window.end)})"
        )
        try:
            draft: WindowDraft = draft_window(call, prompt, window.index)
        except llm.ModelUnreachable:
            # No server answered. That is not an incomplete draft to retry later: name it.
            raise
        except ModelCallTimeout:
            # The next window would most likely hang as long. The windows done so far are saved.
            raise
        except (llm.ModelError, ModelCallError, OSError) as exc:
            message = str(exc)
            if not message.startswith("model call failed"):
                message = f"model call failed: {message}"
            draft = WindowDraft(window.index, [], "", "", message)
        (answers / f"window-{window.index:02d}{suffix}.txt").write_text(
            draft.answer, encoding="utf-8"
        )
        entry = {
            "window": window.index,
            "start": transcript_mod.hms(window.start),
            "end": transcript_mod.hms(window.end),
            "items": draft.items,
            "error": draft.error,
            "receipt": draft.receipt,
        }
        if (
            retry_empty
            and draft.error
            and not draft.answer.strip()
            and ("model answer was empty" in draft.error or "no JSON array" in draft.error)
        ):
            log(f"[{video_id}] recap part {window.index}{suffix} returned no answer; retrying")
            return run_one(window, prompt, suffix + "-retry", retry_empty=False)
        # A cut-off answer is no answer. The window is split in half and asked again: a long,
        # fact-dense part can ask for more output than the model will give in one call.
        if draft.error and "output cap" in draft.error:
            halves = split_window(window, segments)
            if len(halves) > 1:
                log(f"[{video_id}] recap part {window.index}{suffix} hit the output cap; splitting")
                out_entries: list[dict[str, Any]] = []
                for half_suffix, half in zip("ab", halves):
                    out_entries.extend(run_one(half, prompt_for(half), suffix + half_suffix))
                return out_entries
        return [entry]

    for window in cut:
        prompt = prompt_for(window)
        fingerprint = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
        entries = cached.get(window.index, [])
        if (
            entries
            and all(
                not entry["error"] and entry.get("input_hash") == fingerprint for entry in entries
            )
            and entries[0]["start"] == transcript_mod.hms(window.start)
            and entries[-1]["end"] == transcript_mod.hms(window.end)
        ):
            log(f"[{video_id}] recap: reusing part {window.index}")
            results.extend(entries)
        else:
            entries = run_one(window, prompt, "")
            for entry in entries:
                entry["input_hash"] = fingerprint
            results.extend(entries)
        remaining = [
            entry
            for part in cut
            if part.index > window.index
            for entry in cached.get(part.index, [])
        ]
        _write(draft_file, {"model": model, "windows": results + remaining})
    failed = [entry for entry in results if entry["error"]]
    if failed:
        detail = ", ".join(
            f"{entry['start']} to {entry['end']}: {entry['error']}" for entry in failed
        )
        raise IncompleteRecapError(
            f"recap coverage incomplete ({detail}); retry with --reuse-draft"
        )
    return results
