from __future__ import annotations

import asyncio
import json
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from task_manager_agent.config import settings


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not candidate:
        return None
    if candidate.endswith("Z"):
        candidate = candidate[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _calendar_boundary(value: Any) -> tuple[str | None, str | None]:
    if not isinstance(value, dict):
        return None, None
    if value.get("dateTime"):
        timestamp = value.get("dateTime")
        return timestamp, timestamp[:10] if isinstance(timestamp, str) and len(timestamp) >= 10 else None
    if value.get("date"):
        date_value = value.get("date")
        return date_value, date_value if isinstance(date_value, str) else None
    return None, None


def _safe_lower(value: Any) -> str | None:
    return value.lower() if isinstance(value, str) else None


def _stringify_mcp_content(block: Any) -> str:
    text = getattr(block, "text", None)
    if isinstance(text, str):
        return text

    for attribute in ("structuredContent", "structured_content", "content"):
        value = getattr(block, attribute, None)
        if value is None:
            continue
        if isinstance(value, str):
            return value
        try:
            return json.dumps(value, ensure_ascii=True)
        except TypeError:
            continue

    try:
        dumped = block.model_dump() if hasattr(block, "model_dump") else block
        return json.dumps(dumped, ensure_ascii=True)
    except TypeError:
        return str(block)


def _extract_mcp_payload(result: Any) -> Any:
    structured = getattr(result, "structuredContent", None)
    if structured is not None:
        return structured

    content = getattr(result, "content", None) or []
    if not content:
        return None

    joined = "\n".join(_stringify_mcp_content(block) for block in content if block is not None).strip()
    if not joined:
        return None

    try:
        return json.loads(joined)
    except json.JSONDecodeError:
        return joined


def _apply_network_env() -> None:
    os.environ.update(settings.sanitized_env)


def _safe_json_loads(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    candidate = value.strip()
    if not candidate:
        return value
    if candidate.startswith("```"):
        candidate = re.sub(r"^```(?:json)?\s*", "", candidate)
        candidate = re.sub(r"\s*```$", "", candidate)
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        pass
    for opener, closer in (("{", "}"), ("[", "]")):
        start = candidate.find(opener)
        end = candidate.rfind(closer)
        if start == -1 or end == -1 or end <= start:
            continue
        snippet = candidate[start : end + 1]
        try:
            return json.loads(snippet)
        except json.JSONDecodeError:
            continue
    return value


def _coerce_mcp_rows(payload: Any) -> list[dict[str, Any]] | None:
    parsed = _safe_json_loads(payload)
    if isinstance(parsed, list):
        return [item for item in parsed if isinstance(item, dict)]
    if isinstance(parsed, dict):
        for key in ("documents", "items", "results", "data", "rows"):
            value = parsed.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
            if isinstance(value, str):
                nested = _safe_json_loads(value)
                if isinstance(nested, list):
                    return [item for item in nested if isinstance(item, dict)]
        return [parsed]
    return None


def _quote_ident(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
        raise ValueError(f"Invalid SQL identifier: {value}")
    return f'"{value}"'


def _quote_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _run_coro(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    result: dict[str, Any] = {}
    error: dict[str, BaseException] = {}

    def _runner() -> None:
        try:
            result["value"] = asyncio.run(coro)
        except BaseException as exc:
            error["value"] = exc

    thread = threading.Thread(target=_runner, daemon=True)
    thread.start()
    thread.join()

    if "value" in error:
        raise error["value"]
    return result.get("value")


class SupabaseMcpBridge:
    def __init__(self) -> None:
        self._tool_cache: list[dict[str, Any]] | None = None

    @property
    def enabled(self) -> bool:
        return bool(
            settings.enable_supabase_mcp
            and settings.supabase_project_ref
            and settings.supabase_access_token
        )

    async def _with_session(self, callback):
        async with streamablehttp_client(
            url=settings.supabase_mcp_endpoint,
            headers=settings.supabase_mcp_headers,
            timeout=timedelta(seconds=settings.supabase_mcp_timeout_seconds),
            sse_read_timeout=timedelta(seconds=settings.supabase_mcp_timeout_seconds),
            terminate_on_close=True,
        ) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                return await callback(session)

    async def _list_tools_async(self) -> list[dict[str, Any]]:
        async def _callback(session: ClientSession) -> list[dict[str, Any]]:
            response = await session.list_tools()
            return [
                {
                    "name": tool.name,
                    "description": tool.description or "",
                    "input_schema": tool.inputSchema or {},
                }
                for tool in response.tools
            ]

        return await self._with_session(_callback)

    def list_tools(self) -> list[dict[str, Any]]:
        if self._tool_cache is None:
            try:
                self._tool_cache = _run_coro(self._list_tools_async())
            except Exception as exc:
                print(f"  - Supabase MCP discovery skipped ({exc}).")
                self._tool_cache = []
        return self._tool_cache

    async def _call_tool_async(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        async def _callback(session: ClientSession) -> Any:
            result = await session.call_tool(tool_name, arguments=arguments)
            if getattr(result, "isError", False):
                raise RuntimeError(f"MCP tool {tool_name} failed")
            return _extract_mcp_payload(result)

        return await self._with_session(_callback)

    def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        return _run_coro(self._call_tool_async(tool_name, arguments))

    def _match_tool(self, *required_terms: str, preferred_terms: tuple[str, ...] = ()) -> dict[str, Any] | None:
        matches: list[tuple[int, dict[str, Any]]] = []
        for tool in self.list_tools():
            haystack = f"{tool['name']} {tool['description']}".lower()
            if not all(term in haystack for term in required_terms):
                continue
            score = sum(1 for term in preferred_terms if term in haystack)
            matches.append((score, tool))
        if not matches:
            return None
        matches.sort(key=lambda item: (item[0], item[1]["name"]), reverse=True)
        return matches[0][1]

    def _schema_properties(self, tool: dict[str, Any]) -> set[str]:
        schema = tool.get("input_schema") or {}
        properties = schema.get("properties") or {}
        return set(properties.keys())

    def _build_sql_args(self, tool: dict[str, Any], sql: str) -> dict[str, Any]:
        aliases = {"query": sql, "sql": sql, "statement": sql}
        args = {key: value for key, value in aliases.items() if key in self._schema_properties(tool)}
        return args or {"query": sql}

    def query_collection(self, collection: str, user_id: str, limit: int = 20) -> list[dict[str, Any]] | None:
        if not self.enabled:
            return None
        tool = self._match_tool("execute", "sql", preferred_terms=("database",))
        if not tool:
            return None
        sql = (
            "select coalesce(json_agg(t), '[]'::json) as data "
            f"from (select * from {_quote_ident(collection)} "
            f"where user_id = {_quote_literal(user_id)} "
            f"order by updated_at desc nulls last, created_at desc nulls last, synced_at desc nulls last "
            f"limit {max(int(limit), 1)}) t;"
        )
        try:
            payload = self.call_tool(tool["name"], self._build_sql_args(tool, sql))
        except Exception as exc:
            print(f"  - Supabase MCP query skipped ({exc}).")
            return None
        return _coerce_mcp_rows(payload)


class SupabaseRepository:
    def __init__(self) -> None:
        self.available = False
        self._initialization_attempted = False
        self._mcp = SupabaseMcpBridge()

    def _ensure_client(self) -> bool:
        if self._initialization_attempted:
            return self.available
        self._initialization_attempted = True
        self.available = bool(settings.supabase_rest_url and settings.supabase_key)
        if self.available:
            print(f"  - Supabase REST endpoint: {settings.supabase_rest_url}")
            print("  - Supabase persistence client initialized.")
        else:
            print("  - Supabase persistence unavailable (missing SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY).")
        return self.available

    def _request(
        self,
        method: str,
        table: str,
        *,
        query: dict[str, Any] | None = None,
        payload: Any | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> Any:
        if not self._ensure_client() or not settings.supabase_rest_url:
            return None
        _apply_network_env()
        url = f"{settings.supabase_rest_url}/{table}"
        if query:
            filtered_query = {key: value for key, value in query.items() if value is not None and value != ""}
            if filtered_query:
                url = f"{url}?{urllib.parse.urlencode(filtered_query)}"
        headers = dict(settings.supabase_headers)
        if extra_headers:
            headers.update(extra_headers)
        body = None if payload is None else json.dumps(payload, ensure_ascii=True).encode("utf-8")
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request) as response:
                raw = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            self.available = False
            details = exc.read().decode("utf-8", errors="replace")
            print(f"  - Supabase request skipped ({exc.code}: {details}).")
            return None
        except Exception as exc:
            self.available = False
            print(f"  - Supabase request skipped ({exc}).")
            return None
        if not raw.strip():
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return raw

    def _set_document(self, collection: str, document_id: str, payload: dict[str, Any]) -> None:
        row = {"id": document_id, **payload}
        self._request(
            "POST",
            collection,
            query={"on_conflict": "id"},
            payload=row,
            extra_headers={"Prefer": "resolution=merge-duplicates,return=minimal"},
        )

    def _add_document(self, collection: str, payload: dict[str, Any]) -> None:
        row_id = payload.get("id") or str(uuid.uuid4())
        row = {"id": row_id, **payload}
        self._request("POST", collection, payload=row, extra_headers={"Prefer": "return=minimal"})

    def _native_collection_documents(self, collection: str, user_id: str, limit: int = 50) -> list[dict[str, Any]]:
        response = self._request(
            "GET",
            collection,
            query={
                "select": "*",
                "user_id": f"eq.{user_id}",
                "order": "updated_at.desc.nullslast,created_at.desc.nullslast,synced_at.desc.nullslast",
                "limit": max(limit, 1),
            },
        )
        if isinstance(response, list):
            return [item for item in response if isinstance(item, dict)]
        if isinstance(response, dict):
            return [response]
        return []

    def _collection_documents(self, collection: str, user_id: str, limit: int = 50) -> list[dict[str, Any]]:
        documents = self._mcp.query_collection(collection, user_id=user_id, limit=limit)
        if documents is not None:
            return documents
        return self._native_collection_documents(collection, user_id=user_id, limit=limit)

    def save_google_connection(
        self,
        *,
        user_id: str,
        google_email: str,
        refresh_token: str,
        access_token: str = "",
        expiry: str = "",
        scopes: list[str] | None = None,
    ) -> None:
        self._set_document(
            "google_oauth_connections",
            user_id,
            {
                "id": user_id,
                "user_id": user_id,
                "google_email": google_email,
                "refresh_token": refresh_token,
                "access_token": access_token,
                "token_expiry": expiry,
                "scopes": scopes or [],
                "updated_at": utc_now_iso(),
                "connected_at": utc_now_iso(),
            },
        )

    def update_google_connection_tokens(
        self,
        *,
        user_id: str,
        access_token: str = "",
        expiry: str = "",
    ) -> None:
        current = self.get_google_connection(user_id)
        if not current:
            return
        self._set_document(
            "google_oauth_connections",
            user_id,
            {
                **current,
                "id": user_id,
                "user_id": user_id,
                "access_token": access_token or current.get("access_token", ""),
                "token_expiry": expiry or current.get("token_expiry", ""),
                "updated_at": utc_now_iso(),
            },
        )

    def get_google_connection(self, user_id: str) -> dict[str, Any] | None:
        response = self._request(
            "GET",
            "google_oauth_connections",
            query={
                "select": "*",
                "user_id": f"eq.{user_id}",
                "limit": 1,
            },
        )
        if isinstance(response, list):
            return next((item for item in response if isinstance(item, dict)), None)
        if isinstance(response, dict):
            return response
        return None

    def get_google_connection_by_email(self, google_email: str) -> dict[str, Any] | None:
        response = self._request(
            "GET",
            "google_oauth_connections",
            query={
                "select": "*",
                "google_email": f"eq.{google_email}",
                "limit": 1,
            },
        )
        if isinstance(response, list):
            return next((item for item in response if isinstance(item, dict)), None)
        if isinstance(response, dict):
            return response
        return None

    def list_google_connections(self, limit: int = 10) -> list[dict[str, Any]]:
        response = self._request(
            "GET",
            "google_oauth_connections",
            query={
                "select": "*",
                "order": "updated_at.desc.nullslast,connected_at.desc.nullslast",
                "limit": max(limit, 1),
            },
        )
        if isinstance(response, list):
            return [item for item in response if isinstance(item, dict)]
        if isinstance(response, dict):
            return [response]
        return []

    def delete_google_connection(self, user_id: str) -> None:
        self._request("DELETE", "google_oauth_connections", query={"user_id": f"eq.{user_id}"})

    def create_oauth_state(self, *, user_id: str, session_id: str = "", redirect_to: str = "") -> str:
        state = str(uuid.uuid4())
        self._set_document(
            "oauth_states",
            state,
            {
                "id": state,
                "state": state,
                "user_id": user_id,
                "session_id": session_id,
                "redirect_to": redirect_to,
                "created_at": utc_now_iso(),
            },
        )
        return state

    def get_oauth_state(self, state: str) -> dict[str, Any] | None:
        response = self._request(
            "GET",
            "oauth_states",
            query={
                "select": "*",
                "state": f"eq.{state}",
                "limit": 1,
            },
        )
        record = None
        if isinstance(response, list):
            record = next((item for item in response if isinstance(item, dict)), None)
        elif isinstance(response, dict):
            record = response
        if not record:
            return None

        created_at = _parse_iso_datetime(record.get("created_at"))
        expires_at = created_at + timedelta(minutes=settings.google_oauth_state_ttl_minutes) if created_at else None
        now = datetime.now(timezone.utc)
        if expires_at and now > expires_at:
            self._request("DELETE", "oauth_states", query={"state": f"eq.{state}"})
            return None
        return record

    def delete_oauth_state(self, state: str) -> None:
        self._request("DELETE", "oauth_states", query={"state": f"eq.{state}"})

    def upsert_event(self, event: dict[str, Any], *, user_id: str, google_email: str = "") -> None:
        event_id = event.get("id")
        if not event_id:
            return
        start_value, start_date = _calendar_boundary(event.get("start"))
        end_value, end_date = _calendar_boundary(event.get("end"))
        payload = {
            "id": f"{user_id}:event:{event_id}",
            "user_id": user_id,
            "google_email": google_email,
            "entity_type": "calendar_event",
            "event_id": event_id,
            "summary": event.get("summary"),
            "summary_lower": _safe_lower(event.get("summary")),
            "status": event.get("status"),
            "deleted": event.get("status") == "cancelled",
            "html_link": event.get("htmlLink"),
            "location": event.get("location"),
            "location_lower": _safe_lower(event.get("location")),
            "description": event.get("description"),
            "start": event.get("start"),
            "end": event.get("end"),
            "start_value": start_value,
            "start_date": start_date,
            "end_value": end_value,
            "end_date": end_date,
            "updated": event.get("updated"),
            "updated_at": event.get("updated") or utc_now_iso(),
            "synced_at": utc_now_iso(),
        }
        self._set_document("calendar_events", payload["id"], payload)

    def mark_event_deleted(self, event_id: str, *, user_id: str, google_email: str = "", reason: str | None = None) -> None:
        self._set_document(
            "calendar_events",
            f"{user_id}:event:{event_id}",
            {
                "id": f"{user_id}:event:{event_id}",
                "user_id": user_id,
                "google_email": google_email,
                "entity_type": "calendar_event",
                "event_id": event_id,
                "status": "cancelled",
                "deleted": True,
                "delete_reason": reason,
                "updated_at": utc_now_iso(),
                "synced_at": utc_now_iso(),
            },
        )

    def upsert_task(self, task: dict[str, Any], tasklist_id: str, *, user_id: str, google_email: str = "") -> None:
        task_id = task.get("id")
        if not task_id:
            return
        due_value = task.get("due")
        payload = {
            "id": f"{user_id}:task:{task_id}",
            "user_id": user_id,
            "google_email": google_email,
            "entity_type": "google_task",
            "task_id": task_id,
            "tasklist_id": tasklist_id,
            "title": task.get("title"),
            "title_lower": _safe_lower(task.get("title")),
            "status": task.get("status"),
            "deleted": False,
            "due": task.get("due"),
            "due_date": due_value[:10] if isinstance(due_value, str) and len(due_value) >= 10 else None,
            "notes": task.get("notes"),
            "completed": task.get("completed"),
            "updated": task.get("updated"),
            "parent": task.get("parent"),
            "position": task.get("position"),
            "web_view_link": task.get("webViewLink"),
            "updated_at": task.get("updated") or utc_now_iso(),
            "synced_at": utc_now_iso(),
        }
        self._set_document("google_tasks", payload["id"], payload)

    def mark_task_deleted(self, task_id: str, tasklist_id: str, *, user_id: str, google_email: str = "") -> None:
        self._set_document(
            "google_tasks",
            f"{user_id}:task:{task_id}",
            {
                "id": f"{user_id}:task:{task_id}",
                "user_id": user_id,
                "google_email": google_email,
                "entity_type": "google_task",
                "task_id": task_id,
                "tasklist_id": tasklist_id,
                "deleted": True,
                "status": "deleted",
                "updated_at": utc_now_iso(),
                "synced_at": utc_now_iso(),
            },
        )

    def log_workflow(
        self,
        workflow_type: str,
        user_request: str,
        summary: str,
        *,
        user_id: str,
        google_email: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self._add_document(
            "workflow_logs",
            {
                "workflow_id": str(uuid.uuid4()),
                "user_id": user_id,
                "google_email": google_email,
                "workflow_type": workflow_type,
                "user_request": user_request,
                "summary": summary,
                "metadata": metadata or {},
                "created_at": utc_now_iso(),
                "updated_at": utc_now_iso(),
            },
        )

    def query_cached_events(
        self,
        *,
        user_id: str,
        query: str = "",
        start_date: str = "",
        end_date: str = "",
        include_deleted: bool = False,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        normalized_query = query.strip().lower()
        items = self._collection_documents("calendar_events", user_id=user_id, limit=max(limit, 50))
        filtered: list[dict[str, Any]] = []
        for item in items:
            if not include_deleted and item.get("deleted"):
                continue
            if start_date and isinstance(item.get("start_date"), str) and item["start_date"] < start_date:
                continue
            if end_date and isinstance(item.get("start_date"), str) and item["start_date"] > end_date:
                continue
            if normalized_query:
                haystack = " ".join(
                    str(item.get(field, "") or "")
                    for field in ("summary", "summary_lower", "location", "location_lower", "description")
                ).lower()
                if normalized_query not in haystack:
                    continue
            filtered.append(item)
            if len(filtered) >= limit:
                break
        return filtered

    def query_cached_tasks(
        self,
        *,
        user_id: str,
        query: str = "",
        due_date: str = "",
        status: str = "",
        include_deleted: bool = False,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        normalized_query = query.strip().lower()
        normalized_status = status.strip().lower()
        items = self._collection_documents("google_tasks", user_id=user_id, limit=max(limit, 50))
        filtered: list[dict[str, Any]] = []
        for item in items:
            if not include_deleted and item.get("deleted"):
                continue
            item_status = str(item.get("status", "") or "").lower()
            if normalized_status and item_status != normalized_status:
                continue
            if due_date and item.get("due_date") != due_date:
                continue
            if normalized_query:
                haystack = " ".join(
                    str(item.get(field, "") or "")
                    for field in ("title", "title_lower", "notes", "task_id")
                ).lower()
                if normalized_query not in haystack:
                    continue
            filtered.append(item)
            if len(filtered) >= limit:
                break
        return filtered

    def query_workflow_logs(
        self,
        *,
        user_id: str,
        query: str = "",
        workflow_type: str = "",
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        normalized_query = query.strip().lower()
        normalized_workflow_type = workflow_type.strip().lower()
        items = self._collection_documents("workflow_logs", user_id=user_id, limit=max(limit, 50))
        filtered: list[dict[str, Any]] = []
        for item in items:
            if normalized_workflow_type and str(item.get("workflow_type", "")).lower() != normalized_workflow_type:
                continue
            if normalized_query:
                haystack = " ".join(
                    str(item.get(field, "") or "")
                    for field in ("workflow_type", "user_request", "summary")
                ).lower()
                if normalized_query not in haystack:
                    continue
            filtered.append(item)
            if len(filtered) >= limit:
                break
        return filtered


repository = SupabaseRepository()
