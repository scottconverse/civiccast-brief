"""Small aggregations for model usage, timeline and next runs."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, cast

from civiccast_brief.status.log_parser import ModelCall
from civiccast_brief.status.tasks import TaskInfo


def _aware(value: datetime) -> datetime:
    return value.astimezone() if value.tzinfo is None else value


def _as_dict(value: object) -> dict[str, Any] | None:
    return cast(dict[str, Any], value) if isinstance(value, dict) else None


def _as_object_list(value: object) -> list[object]:
    return cast(list[object], value) if isinstance(value, list) else []


def _category(call: ModelCall) -> str:
    if call.provider.lower() == "claude":
        return "claude"
    if call.provider.lower() == "commandcode" or "deepseek" in call.model.lower():
        return "deepseek"
    return "other"


def _period_rows(calls: list[ModelCall], start: datetime) -> dict[str, Any]:
    by_model: dict[tuple[str, str], dict[str, Any]] = {}
    for call in calls:
        if _aware(call.at) < start:
            continue
        key = (call.provider, call.model)
        row = by_model.setdefault(
            key,
            {
                "provider": call.provider,
                "model": call.model,
                "calls": 0,
                "tokens_in": 0,
                "tokens_out": 0,
                "seconds": 0.0,
                "fallback_calls": 0,
            },
        )
        row["calls"] += 1
        row["tokens_in"] += call.tokens_in
        row["tokens_out"] += call.tokens_out
        row["seconds"] += call.seconds
        if call.fallback or _category(call) == "deepseek":
            row["fallback_calls"] += 1
    models = sorted(
        by_model.values(),
        key=lambda row: (-int(row["calls"]), str(row["provider"]), str(row["model"])),
    )
    for row in models:
        row["seconds"] = round(float(row["seconds"]), 1)
    return {
        "calls": sum(int(row["calls"]) for row in models),
        "tokens_in": sum(int(row["tokens_in"]) for row in models),
        "tokens_out": sum(int(row["tokens_out"]) for row in models),
        "seconds": round(sum(float(row["seconds"]) for row in models), 1),
        "models": models,
    }


def summarize_models(
    calls: list[ModelCall], *, now: datetime, available: bool = True
) -> dict[str, Any]:
    """Today / 7 days / 30 days, provider-model rows, Claude/DeepSeek share and daily calls."""
    current = _aware(now)
    local_today = current.replace(hour=0, minute=0, second=0, microsecond=0)
    periods = {
        "today": _period_rows(calls, local_today),
        "7d": _period_rows(calls, current - timedelta(days=7)),
        "30d": _period_rows(calls, current - timedelta(days=30)),
    }
    recent = [call for call in calls if _aware(call.at) >= current - timedelta(days=30)]
    split = {"claude": 0, "deepseek": 0, "other": 0, "fallback": 0}
    for call in recent:
        category = _category(call)
        split[category] += 1
        if call.fallback or category == "deepseek":
            split["fallback"] += 1
    total = sum(split[key] for key in ("claude", "deepseek", "other"))
    share = {
        "total_calls": total,
        "claude": split["claude"],
        "deepseek": split["deepseek"],
        "other": split["other"],
        "fallback": split["fallback"],
        "claude_percent": round(split["claude"] / total * 100.0, 1) if total else 0.0,
        "deepseek_percent": round(split["deepseek"] / total * 100.0, 1) if total else 0.0,
    }
    local_day = current.date()
    day_rows: list[dict[str, Any]] = []
    by_day: dict[str, dict[str, int]] = {}
    for offset in range(29, -1, -1):
        day = (local_day - timedelta(days=offset)).isoformat()
        by_day[day] = {"claude": 0, "deepseek": 0, "other": 0}
        day_rows.append({"date": day, "claude": 0, "deepseek": 0, "other": 0, "total": 0})
    for call in recent:
        day = _aware(call.at).astimezone().date().isoformat()
        bucket = by_day.get(day)
        if bucket is not None:
            bucket[_category(call)] += 1
    for row in day_rows:
        bucket = by_day[str(row["date"])]
        row.update(bucket)
        row["total"] = bucket["claude"] + bucket["deepseek"] + bucket["other"]
    return {
        "available": available,
        "periods": periods,
        "share": share,
        "by_day": day_rows,
    }


def _parse(value: object) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return _aware(moment)


def build_timeline(
    *,
    city_events: list[dict[str, Any]],
    tasks: dict[str, TaskInfo],
    backups: dict[str, Any],
    now: datetime,
) -> dict[str, Any]:
    """Last seven days of runs/deploys/backups and the next seven days of scheduled work."""
    current = _aware(now)
    past_cutoff = current - timedelta(days=7)
    past: list[dict[str, Any]] = []
    for event in city_events:
        at = _parse(event.get("at"))
        if at is None or at < past_cutoff or at > current:
            continue
        past.append({**event, "_sort": at.isoformat()})

    last = _as_dict(backups.get("last_result"))
    last_day = str(last.get("at") or "")[:10] if last else ""
    for folder_obj in _as_object_list(backups.get("folders")):
        folder = _as_dict(folder_obj)
        if folder is None:
            continue
        date_text = str(folder.get("date") or "")
        try:
            day = datetime.fromisoformat(f"{date_text}T23:00:00").astimezone()
        except ValueError:
            continue
        if day < past_cutoff or day > current:
            continue
        if date_text == last_day and last is not None:
            at_text = str(last.get("at"))
            at = _parse(at_text)
            if at is None:
                continue
            ok = str(last.get("status") or "").upper() == "OK"
        else:
            at = day
            at_text = at.isoformat()
            ok = True
        past.append(
            {
                "at": at_text,
                "kind": "backup",
                "ok": ok,
                "label": f"Backup {date_text}",
                "city": "Backup",
                "detail": "",
                "_sort": at.isoformat(),
            }
        )
    past.sort(key=lambda event: str(event.get("_sort") or ""))
    for event in past:
        event.pop("_sort", None)

    future_cutoff = current + timedelta(days=7)
    future: list[dict[str, Any]] = []
    for task in tasks.values():
        if not task.installed or task.state == "Disabled" or task.next_run is None:
            continue
        next_run = _aware(task.next_run)
        if not (current <= next_run <= future_cutoff):
            continue
        if task.name.startswith("CivicCast Brief weekly ("):
            city = task.name.removeprefix("CivicCast Brief weekly (").removesuffix(")")
            kind = "run"
            label = f"{city}: weekly run"
        elif task.name == "CivicCast Brief backup":
            city, kind, label = "Backup", "backup", "Backup"
        elif task.name == "CivicCast Brief desk":
            city, kind, label = "Desk", "desk", "Desk"
        else:
            city, kind, label = task.name, "task", task.name
        future.append(
            {
                "at": next_run.isoformat(),
                "kind": kind,
                "ok": True,
                "label": label,
                "city": city,
                "task": task.name,
            }
        )
    future.sort(key=lambda event: _parse(event.get("at")) or current)
    return {"past": past, "future": future}
