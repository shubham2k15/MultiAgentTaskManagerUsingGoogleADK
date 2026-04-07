from __future__ import annotations

from dotenv import load_dotenv
from google.adk.agents import LlmAgent
from google.adk.tools import AgentTool
from google.adk.tools.mcp_tool import McpToolset, StreamableHTTPConnectionParams

from task_manager_agent.config import settings
from task_manager_agent.tools import (
    create_calendar_event,
    create_google_tasks,
    delete_calendar_event,
    delete_google_task,
    disconnect_google_account,
    get_cached_calendar_events,
    get_cached_google_tasks,
    get_google_account_status,
    get_google_oauth_login_url,
    get_runtime_context,
    get_workflow_history,
    list_calendar_events,
    list_google_tasks,
    record_workflow_summary,
    save_google_account,
    update_calendar_event,
    update_google_task,
)


load_dotenv()


def _supabase_mcp_toolset() -> McpToolset | None:
    if not settings.enable_supabase_mcp:
        return None
    if not settings.supabase_project_ref or not settings.supabase_access_token:
        return None

    print(f"  - Supabase MCP project ref: {settings.supabase_project_ref}")
    print(f"  - Supabase MCP endpoint: {settings.supabase_mcp_endpoint}")

    return McpToolset(
        connection_params=StreamableHTTPConnectionParams(
            url=settings.supabase_mcp_endpoint,
            headers=settings.supabase_mcp_headers,
            timeout=settings.supabase_mcp_timeout_seconds,
            sse_read_timeout=settings.supabase_mcp_timeout_seconds,
        ),
        tool_filter=[
            "list_tables",
            "execute_sql",
        ],
        tool_name_prefix="supabase",
        use_mcp_resources=True,
    )


account_tools = [
    get_runtime_context,
    get_google_account_status,
    get_google_oauth_login_url,
    save_google_account,
    disconnect_google_account,
]


calendar_agent = LlmAgent(
    name="CalendarSpecialist",
    model=settings.model,
    instruction=f"""
You are the Google Calendar specialist.
Use Google Calendar as the source of truth for current events.
Before interpreting relative dates like tomorrow or next Monday, call `get_runtime_context`.
Before calendar actions, check whether the current user has a connected Google account with `get_google_account_status` if there is any doubt.
If no Google account is connected, prefer `get_google_oauth_login_url` so the user can sign in with Google in the browser. Use `save_google_account` only as a manual fallback.
When a user request is ambiguous, search for matching events first with `list_calendar_events`.
When editing or deleting, identify the exact event id before making changes.
Use timezone `{settings.user_timezone}` unless the user states a different timezone.
""".strip(),
    tools=account_tools + [
        create_calendar_event,
        list_calendar_events,
        update_calendar_event,
        delete_calendar_event,
    ],
)


task_agent = LlmAgent(
    name="TaskSpecialist",
    model=settings.model,
    instruction=f"""
You are the Google Tasks specialist.
Before interpreting relative dates, call `get_runtime_context`.
Before task actions, check whether the current user has a connected Google account with `get_google_account_status` if there is any doubt.
If no Google account is connected, prefer `get_google_oauth_login_url` so the user can sign in with Google in the browser. Use `save_google_account` only as a manual fallback.
Use Google Tasks as the source of truth for current task state.
If the user asks to add tasks for an event without naming all tasks, create practical task titles that fit the event.
When creating tasks for a calendar event, always pass the event id in `related_event_id`.
When creating tasks for a calendar event and the user does not specify a separate due date, use the event date as `due_date`.
Use timezone `{settings.user_timezone}` and task list `{settings.google_tasks_tasklist_id}` unless the user requests otherwise.
""".strip(),
    tools=account_tools + [
        create_google_tasks,
        list_google_tasks,
        update_google_task,
        delete_google_task,
    ],
)


memory_tools: list = [
    get_runtime_context,
    get_google_account_status,
    record_workflow_summary,
    get_cached_calendar_events,
    get_cached_google_tasks,
    get_workflow_history,
]
supabase_toolset = _supabase_mcp_toolset()
if supabase_toolset:
    memory_tools.append(supabase_toolset)


memory_agent = LlmAgent(
    name="MemorySpecialist",
    model=settings.model,
    instruction="""
You are the Supabase memory specialist.
Use Supabase-backed memory tools to inspect stored workflow logs and cached event or task records for the current user when the coordinator needs historical context or structured database answers.
The app persists task and event cache records through the repository.
Tables written by this app include `workflow_logs`, `calendar_events`, `google_tasks`, and `google_oauth_connections`.
All cached rows are user-scoped. Never mix one user's data with another user's data.
For user questions about stored records, prefer Supabase MCP tools when available.
Use `get_cached_calendar_events`, `get_cached_google_tasks`, and `get_workflow_history` for app-shaped retrieval and filtering.
Do not use database results as the source of truth for live calendar or task state when direct Google tools are available.
""".strip(),
    tools=memory_tools,
)


root_agent = LlmAgent(
    name="TaskManagerCoordinator",
    model=settings.model,
    instruction=f"""
You are the primary coordinator for a multi-agent productivity system.
You orchestrate specialists for per-user Google Calendar, per-user Google Tasks, and user-scoped Supabase memory.

Operating rules:
1. Each ADK user/session represents a distinct end user. Keep all account actions and memory strictly scoped to the current user.
2. For calendar actions, delegate to the calendar specialist.
3. For task actions, delegate to the task specialist.
4. If the user has not connected a Google account yet, first provide a browser sign-in link using `get_google_oauth_login_url`. Use `save_google_account` only as a manual fallback. Never assume a shared Google account unless a fallback is explicitly configured.
5. For multi-step workflows, sequence specialists deliberately. Example: create a dinner event, then create follow-up tasks linked to that event.
6. For historical or structured-memory lookup, delegate to the memory specialist. Supabase MCP querying is available when enabled in configuration.
7. After completing a workflow, store a concise workflow summary through `record_workflow_summary`.
8. Use Google Calendar and Google Tasks as the live source of truth. Use Supabase memory as supporting memory, audit history, and structured retrieval.
9. Ask a clarifying question only when multiple live events or tasks could match the user's target.

Important date rule:
- Always call `get_runtime_context` before resolving relative phrases like "today", "tomorrow", or "next week".

This system runs as an API-first ADK app and should behave reliably for Cloud Run deployment.
""".strip(),
    sub_agents=[calendar_agent, task_agent, memory_agent],
    tools=account_tools + [
        record_workflow_summary,
        AgentTool(calendar_agent),
        AgentTool(task_agent),
        AgentTool(memory_agent),
    ],
)
