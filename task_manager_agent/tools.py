from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
import re
from zoneinfo import ZoneInfo

from google.adk.tools import ToolContext

from task_manager_agent.config import settings
from task_manager_agent.google_workspace import (
    build_google_connection_key,
    get_calendar_service,
    get_google_account_connection,
    get_google_oauth_authorization_url,
    get_google_user_profile,
    get_tasks_service,
    remove_google_account_connection,
    store_google_account_connection,
)
from task_manager_agent.persistence import repository


def _runtime_now() -> datetime:
    return datetime.now(ZoneInfo(settings.user_timezone))


def _require_user_id(tool_context: ToolContext | None) -> str:
    if tool_context and tool_context.user_id:
        return tool_context.user_id
    raise RuntimeError("This tool requires a user-scoped ADK session.")


def _require_connection_key(tool_context: ToolContext | None) -> str:
    if tool_context:
        cached_connection_key = str(tool_context.state.get("google_connection_key", "") or "")
        if cached_connection_key:
            return cached_connection_key
    user_id = _require_user_id(tool_context)
    session_id = getattr(getattr(tool_context, "session", None), "id", "") if tool_context else ""
    return build_google_connection_key(user_id=user_id, session_id=session_id or "")


def _current_google_email(connection_key: str) -> str:
    connection = get_google_account_connection(connection_key)
    return str(connection.get("google_email", "") or "") if connection else ""


def _normalize_datetime_for_calendar(value: str, fallback_timezone: str | None = None) -> dict:
    candidate = value.strip()
    if not candidate:
        raise ValueError("A calendar datetime value is required.")
    if candidate.endswith("Z"):
        candidate = candidate.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(candidate)
    if parsed.tzinfo is None:
        return {"dateTime": parsed.isoformat(), "timeZone": fallback_timezone or settings.user_timezone}
    return {"dateTime": parsed.isoformat()}


def _normalize_date_for_tasks(value: str | None) -> str | None:
    if not value:
        return None
    candidate = value.strip()
    if not candidate:
        return None
    parsed_date = _parse_human_date(candidate)
    if parsed_date is not None:
        return f"{parsed_date.isoformat()}T00:00:00.000Z"
    if len(candidate) == 10:
        return f"{candidate}T00:00:00.000Z"
    if candidate.endswith("Z"):
        return candidate
    parsed = datetime.fromisoformat(candidate)
    normalized = parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return normalized.isoformat().replace("+00:00", "Z")


def _strip_ordinal_suffixes(value: str) -> str:
    return re.sub(r"(\d+)(st|nd|rd|th)\b", r"\1", value, flags=re.IGNORECASE)


def _parse_human_date(value: str):
    candidate = _strip_ordinal_suffixes(value.strip())
    if not candidate:
        return None

    lowered = candidate.lower()
    now = _runtime_now().date()
    relative_dates = {
        "today": now,
        "tomorrow": now + timedelta(days=1),
        "yesterday": now - timedelta(days=1),
    }
    if lowered in relative_dates:
        return relative_dates[lowered]

    date_formats = (
        "%Y-%m-%d",
        "%d %B %Y",
        "%d %b %Y",
        "%B %d %Y",
        "%b %d %Y",
        "%d %B, %Y",
        "%d %b, %Y",
        "%B %d, %Y",
        "%b %d, %Y",
    )
    normalized_candidate = " ".join(candidate.replace(",", " ").split())
    for fmt in date_formats:
        try:
            return datetime.strptime(normalized_candidate, fmt).date()
        except ValueError:
            continue
    return None


def _normalize_task_list_boundary(value: str | None, *, end_of_day: bool) -> str | None:
    if not value:
        return None
    candidate = value.strip()
    if not candidate:
        return None
    parsed_date = _parse_human_date(candidate)
    if parsed_date is not None:
        time_component = "23:59:59.999Z" if end_of_day else "00:00:00.000Z"
        return f"{parsed_date.isoformat()}T{time_component}"
    if len(candidate) == 10:
        time_component = "23:59:59.999Z" if end_of_day else "00:00:00.000Z"
        return f"{candidate}T{time_component}"
    if candidate.endswith("Z"):
        return candidate
    parsed = datetime.fromisoformat(candidate)
    normalized = parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return normalized.isoformat().replace("+00:00", "Z")


def _serialize(items: list[dict]) -> str:
    return json.dumps(items, indent=2, ensure_ascii=True)


def get_runtime_context(tool_context: ToolContext | None = None) -> str:
    now = _runtime_now()
    tomorrow = now + timedelta(days=1)
    payload = {
        "current_timestamp": now.isoformat(),
        "current_date": now.date().isoformat(),
        "tomorrow_date": tomorrow.date().isoformat(),
        "timezone": settings.user_timezone,
    }
    if tool_context:
        payload["user_id"] = tool_context.user_id
        payload["session_id"] = getattr(getattr(tool_context, "session", None), "id", "") or ""
    return json.dumps(payload, indent=2, ensure_ascii=True)


def save_google_account(google_email: str, refresh_token: str, tool_context: ToolContext) -> str:
    user_id = _require_user_id(tool_context)
    connection_key = _require_connection_key(tool_context)
    result = store_google_account_connection(
        connection_key=connection_key,
        google_email=google_email.strip(),
        refresh_token=refresh_token.strip(),
    )
    tool_context.state["google_connected_email"] = google_email.strip()
    tool_context.state["google_connection_key"] = connection_key
    return json.dumps({"status": "connected", "user_id": user_id, "connection_key": connection_key, **result}, indent=2, ensure_ascii=True)


def get_google_account_status(tool_context: ToolContext) -> str:
    user_id = _require_user_id(tool_context)
    connection_key = _require_connection_key(tool_context)
    profile = get_google_user_profile(connection_key, user_id=user_id)
    if profile.get("connected"):
        tool_context.state["google_connection_key"] = connection_key
        tool_context.state["google_connected_email"] = str(profile.get("google_email", "") or "")
    return json.dumps(profile, indent=2, ensure_ascii=True)


def get_google_oauth_login_url(tool_context: ToolContext) -> str:
    user_id = _require_user_id(tool_context)
    session_id = getattr(tool_context.session, "id", "") or ""
    url = get_google_oauth_authorization_url(user_id=user_id, session_id=session_id)
    return json.dumps(
        {
            "status": "authorization_required",
            "user_id": user_id,
            "authorization_url": url,
        },
        indent=2,
        ensure_ascii=True,
    )


def disconnect_google_account(tool_context: ToolContext) -> str:
    user_id = _require_user_id(tool_context)
    connection_key = _require_connection_key(tool_context)
    remove_google_account_connection(connection_key)
    tool_context.state["google_connected_email"] = ""
    tool_context.state["google_connection_key"] = ""
    return json.dumps({"status": "disconnected", "user_id": user_id, "connection_key": connection_key}, indent=2, ensure_ascii=True)


def create_calendar_event(
    title: str,
    start_time: str,
    end_time: str,
    description: str = "",
    location: str = "",
    timezone_name: str = "",
    tool_context: ToolContext | None = None,
) -> str:
    user_id = _require_user_id(tool_context)
    connection_key = _require_connection_key(tool_context)
    google_email = _current_google_email(connection_key)
    service = get_calendar_service(connection_key)
    event_body = {
        "summary": title,
        "description": description,
        "location": location,
        "start": _normalize_datetime_for_calendar(start_time, timezone_name or settings.user_timezone),
        "end": _normalize_datetime_for_calendar(end_time, timezone_name or settings.user_timezone),
    }
    event = service.events().insert(calendarId=settings.google_calendar_id, body=event_body).execute()
    repository.upsert_event(event, user_id=user_id, google_email=google_email)
    return json.dumps(
        {
            "status": "created",
            "event_id": event.get("id"),
            "summary": event.get("summary"),
            "start": event.get("start"),
            "end": event.get("end"),
            "html_link": event.get("htmlLink"),
        },
        indent=2,
    )


def list_calendar_events(
    start_time: str = "",
    end_time: str = "",
    max_results: int = 10,
    query: str = "",
    tool_context: ToolContext | None = None,
) -> str:
    user_id = _require_user_id(tool_context)
    connection_key = _require_connection_key(tool_context)
    google_email = _current_google_email(connection_key)
    service = get_calendar_service(connection_key)
    now = _runtime_now()
    time_min = start_time or now.isoformat()
    time_max = end_time or (now + timedelta(days=7)).isoformat()
    response = (
        service.events()
        .list(
            calendarId=settings.google_calendar_id,
            timeMin=time_min,
            timeMax=time_max,
            singleEvents=True,
            orderBy="startTime",
            q=query or None,
            maxResults=max_results,
        )
        .execute()
    )
    items = response.get("items", [])
    for item in items:
        repository.upsert_event(item, user_id=user_id, google_email=google_email)
    return _serialize(items)


def update_calendar_event(
    event_id: str,
    title: str = "",
    start_time: str = "",
    end_time: str = "",
    description: str = "",
    location: str = "",
    timezone_name: str = "",
    tool_context: ToolContext | None = None,
) -> str:
    user_id = _require_user_id(tool_context)
    connection_key = _require_connection_key(tool_context)
    google_email = _current_google_email(connection_key)
    service = get_calendar_service(connection_key)
    event = service.events().get(calendarId=settings.google_calendar_id, eventId=event_id).execute()
    if title:
        event["summary"] = title
    if description:
        event["description"] = description
    if location:
        event["location"] = location
    if start_time:
        event["start"] = _normalize_datetime_for_calendar(start_time, timezone_name or settings.user_timezone)
    if end_time:
        event["end"] = _normalize_datetime_for_calendar(end_time, timezone_name or settings.user_timezone)
    updated = service.events().update(calendarId=settings.google_calendar_id, eventId=event_id, body=event).execute()
    repository.upsert_event(updated, user_id=user_id, google_email=google_email)
    return json.dumps(
        {
            "status": "updated",
            "event_id": updated.get("id"),
            "summary": updated.get("summary"),
            "start": updated.get("start"),
            "end": updated.get("end"),
            "html_link": updated.get("htmlLink"),
        },
        indent=2,
    )


def delete_calendar_event(event_id: str, reason: str = "", tool_context: ToolContext | None = None) -> str:
    user_id = _require_user_id(tool_context)
    connection_key = _require_connection_key(tool_context)
    google_email = _current_google_email(connection_key)
    service = get_calendar_service(connection_key)
    service.events().delete(calendarId=settings.google_calendar_id, eventId=event_id).execute()
    repository.mark_event_deleted(event_id, user_id=user_id, google_email=google_email, reason=reason or None)
    return json.dumps({"status": "deleted", "event_id": event_id}, indent=2)


def create_google_tasks(
    task_titles_csv: str,
    notes: str = "",
    due_date: str = "",
    related_event_id: str = "",
    tasklist_id: str = "",
    tool_context: ToolContext | None = None,
) -> str:
    user_id = _require_user_id(tool_context)
    connection_key = _require_connection_key(tool_context)
    google_email = _current_google_email(connection_key)
    titles = [item.strip() for item in task_titles_csv.split(",") if item.strip()]
    if not titles:
        raise ValueError("task_titles_csv must contain at least one task title.")
    service = get_tasks_service(connection_key)
    resolved_tasklist_id = tasklist_id or settings.google_tasks_tasklist_id
    due = _normalize_date_for_tasks(due_date)
    suffix = f"\nRelated calendar event: {related_event_id}" if related_event_id else ""
    created = []
    for title in titles:
        body = {"title": title}
        if notes or suffix:
            body["notes"] = f"{notes}{suffix}".strip()
        if due:
            body["due"] = due
        task = service.tasks().insert(tasklist=resolved_tasklist_id, body=body).execute()
        repository.upsert_task(task, resolved_tasklist_id, user_id=user_id, google_email=google_email)
        created.append(task)
    return _serialize(created)


def list_google_tasks(
    due_min: str = "",
    due_max: str = "",
    show_completed: bool = False,
    max_results: int = 20,
    tasklist_id: str = "",
    tool_context: ToolContext | None = None,
) -> str:
    user_id = _require_user_id(tool_context)
    connection_key = _require_connection_key(tool_context)
    google_email = _current_google_email(connection_key)
    service = get_tasks_service(connection_key)
    resolved_tasklist_id = tasklist_id or settings.google_tasks_tasklist_id
    normalized_due_min = _normalize_task_list_boundary(due_min, end_of_day=False)
    normalized_due_max = _normalize_task_list_boundary(due_max, end_of_day=True)
    response = (
        service.tasks()
        .list(
            tasklist=resolved_tasklist_id,
            showCompleted=show_completed,
            showHidden=False,
            maxResults=max_results,
            dueMin=normalized_due_min,
            dueMax=normalized_due_max,
        )
        .execute()
    )
    items = response.get("items", [])
    for item in items:
        repository.upsert_task(item, resolved_tasklist_id, user_id=user_id, google_email=google_email)
    return _serialize(items)


def update_google_task(
    task_id: str,
    title: str = "",
    notes: str = "",
    due_date: str = "",
    status: str = "",
    tasklist_id: str = "",
    tool_context: ToolContext | None = None,
) -> str:
    user_id = _require_user_id(tool_context)
    connection_key = _require_connection_key(tool_context)
    google_email = _current_google_email(connection_key)
    service = get_tasks_service(connection_key)
    resolved_tasklist_id = tasklist_id or settings.google_tasks_tasklist_id
    task = service.tasks().get(tasklist=resolved_tasklist_id, task=task_id).execute()
    if title:
        task["title"] = title
    if notes:
        task["notes"] = notes
    if due_date:
        task["due"] = _normalize_date_for_tasks(due_date)
    if status:
        task["status"] = status
    updated = service.tasks().update(tasklist=resolved_tasklist_id, task=task_id, body=task).execute()
    repository.upsert_task(updated, resolved_tasklist_id, user_id=user_id, google_email=google_email)
    return json.dumps(
        {
            "status": "updated",
            "task_id": updated.get("id"),
            "title": updated.get("title"),
            "due": updated.get("due"),
            "task_status": updated.get("status"),
        },
        indent=2,
    )


def delete_google_task(task_id: str, tasklist_id: str = "", tool_context: ToolContext | None = None) -> str:
    user_id = _require_user_id(tool_context)
    connection_key = _require_connection_key(tool_context)
    google_email = _current_google_email(connection_key)
    service = get_tasks_service(connection_key)
    resolved_tasklist_id = tasklist_id or settings.google_tasks_tasklist_id
    service.tasks().delete(tasklist=resolved_tasklist_id, task=task_id).execute()
    repository.mark_task_deleted(task_id, resolved_tasklist_id, user_id=user_id, google_email=google_email)
    return json.dumps({"status": "deleted", "task_id": task_id}, indent=2)


def record_workflow_summary(
    workflow_type: str,
    user_request: str,
    summary: str,
    tool_context: ToolContext | None = None,
) -> str:
    user_id = _require_user_id(tool_context)
    repository.log_workflow(
        workflow_type=workflow_type,
        user_request=user_request,
        summary=summary,
        user_id=user_id,
        google_email=_current_google_email(_require_connection_key(tool_context)),
    )
    return "Workflow summary stored in Supabase."


def get_cached_calendar_events(
    query: str = "",
    start_date: str = "",
    end_date: str = "",
    include_deleted: bool = False,
    limit: int = 20,
    tool_context: ToolContext | None = None,
) -> str:
    user_id = _require_user_id(tool_context)
    items = repository.query_cached_events(
        user_id=user_id,
        query=query,
        start_date=start_date,
        end_date=end_date,
        include_deleted=include_deleted,
        limit=limit,
    )
    return _serialize(items)


def get_cached_google_tasks(
    query: str = "",
    due_date: str = "",
    status: str = "",
    include_deleted: bool = False,
    limit: int = 20,
    tool_context: ToolContext | None = None,
) -> str:
    user_id = _require_user_id(tool_context)
    items = repository.query_cached_tasks(
        user_id=user_id,
        query=query,
        due_date=due_date,
        status=status,
        include_deleted=include_deleted,
        limit=limit,
    )
    return _serialize(items)


def get_workflow_history(
    query: str = "",
    workflow_type: str = "",
    limit: int = 20,
    tool_context: ToolContext | None = None,
) -> str:
    user_id = _require_user_id(tool_context)
    items = repository.query_workflow_logs(
        user_id=user_id,
        query=query,
        workflow_type=workflow_type,
        limit=limit,
    )
    return _serialize(items)
