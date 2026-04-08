from __future__ import annotations

import html
import os
from pathlib import Path

from fastapi import HTTPException
from fastapi import Query
from fastapi.responses import HTMLResponse, RedirectResponse
from google.adk.cli.fast_api import get_fast_api_app

from task_manager_agent.config import settings
from task_manager_agent.google_workspace import exchange_google_oauth_code, get_google_oauth_authorization_url


BASE_DIR = Path(__file__).resolve().parent
os.environ.update(settings.sanitized_env)

app = get_fast_api_app(
    agents_dir=str(BASE_DIR),
    web=True,
    auto_create_session=True,
)


@app.on_event("startup")
async def validate_app_startup() -> None:
    issues = settings.validate_startup()
    if issues:
        joined = "\n- ".join(["Startup configuration error:"] + issues)
        raise RuntimeError(joined)


@app.get("/auth/google/start")
async def auth_google_start(user_id: str, session_id: str = "", redirect_to: str = ""):
    try:
        url = get_google_oauth_authorization_url(
            user_id=user_id,
            session_id=session_id,
            redirect_to=redirect_to,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RedirectResponse(url=url)


@app.get("/local-test", response_class=HTMLResponse)
async def local_test_page(user_id: str = Query(default="user1@example.com")):
    escaped_user_id = html.escape(user_id)
    return HTMLResponse(
        (
            "<html><body style='font-family: sans-serif; max-width: 720px; margin: 40px auto;'>"
            "<h2>Local Google OAuth Test</h2>"
            "<p>Use a different <code>user_id</code> for each local app user you want to test.</p>"
            "<form method='get' action='/auth/google/start'>"
            "<label>User ID</label><br/>"
            f"<input type='text' name='user_id' value='{escaped_user_id}' style='width: 100%; padding: 8px; margin: 8px 0 16px 0;' />"
            "<label>Session ID (optional)</label><br/>"
            "<input type='text' name='session_id' value='' style='width: 100%; padding: 8px; margin: 8px 0 16px 0;' />"
            "<button type='submit' style='padding: 10px 16px;'>Connect Google Account</button>"
            "</form>"
            "<p>Examples:</p>"
            "<ul>"
            "<li><code>alice@example.com</code></li>"
            "<li><code>bob@example.com</code></li>"
            "<li><code>test-user-1</code></li>"
            "</ul>"
            "<p>For testing different Google accounts locally, use separate browser profiles or incognito windows.</p>"
            "</body></html>"
        ),
        status_code=200,
    )


@app.get("/agent-test", response_class=HTMLResponse)
async def agent_test_page(user_id: str = Query(default="user1@example.com")):
    escaped_user_id = html.escape(user_id)
    escaped_app_name = html.escape(os.getenv("ADK_APP_NAME", "task_manager_agent"))
    return HTMLResponse(
        (
            "<html><body style='font-family: sans-serif; max-width: 820px; margin: 40px auto; line-height: 1.5;'>"
            "<h2>Agent Test Helper</h2>"
            "<p>This page helps you keep one local test user stable while you use the ADK chat UI.</p>"
            "<form method='get' action='/auth/google/start'>"
            "<label>User ID</label><br/>"
            f"<input type='text' name='user_id' value='{escaped_user_id}' style='width: 100%; padding: 8px; margin: 8px 0 16px 0;' />"
            "<label>Return To (optional)</label><br/>"
            "<input type='text' name='redirect_to' value='http://localhost:8000/agent-test' style='width: 100%; padding: 8px; margin: 8px 0 16px 0;' />"
            "<button type='submit' style='padding: 10px 16px;'>Connect This User With Google</button>"
            "</form>"
            "<h3>Use This Same User In Chat</h3>"
            f"<p><strong>Chosen user_id:</strong> <code>{escaped_user_id}</code></p>"
            f"<p><strong>App name:</strong> <code>{escaped_app_name}</code></p>"
            "<p>In the chat UI at <a href='http://localhost:8000' target='_blank'>http://localhost:8000</a>, first ask:</p>"
            "<pre style='background:#f5f5f5;padding:12px;border-radius:8px;'>What is my runtime context?</pre>"
            "<p>If the returned <code>user_id</code> is different from the one above, open a fresh incognito window and start there. "
            "For the most reliable flow, connect Google from the same chat session by asking:</p>"
            "<pre style='background:#f5f5f5;padding:12px;border-radius:8px;'>Connect my Google account.</pre>"
            "<p>Once connected, test caching with:</p>"
            "<pre style='background:#f5f5f5;padding:12px;border-radius:8px;'>"
            "List my calendar events for the next 7 days.\n"
            "List my Google tasks.\n"
            "What cached calendar events and Google tasks do you have for me in Supabase?"
            "</pre>"
            "</body></html>"
        ),
        status_code=200,
    )


@app.get("/oauth/google/callback")
async def oauth_google_callback(code: str = "", state: str = "", error: str = ""):
    if error:
        return HTMLResponse(
            f"<html><body><h2>Google sign-in failed</h2><p>{html.escape(error)}</p></body></html>",
            status_code=400,
        )
    if not code or not state:
        return HTMLResponse(
            "<html><body><h2>Missing OAuth parameters</h2></body></html>",
            status_code=400,
        )
    try:
        result = exchange_google_oauth_code(code=code, state=state)
    except Exception as exc:
        return HTMLResponse(
            f"<html><body><h2>Google sign-in failed</h2><pre>{html.escape(str(exc))}</pre></body></html>",
            status_code=400,
        )

    redirect_to = str(result.get("redirect_to", "") or "")
    if redirect_to:
        return RedirectResponse(url=redirect_to)

    google_email = html.escape(str(result.get("google_email", "") or ""))
    user_id = html.escape(str(result.get("user_id", "") or ""))
    return HTMLResponse(
        (
            "<html><body>"
            "<h2>Google account connected</h2>"
            f"<p>User ID: {user_id}</p>"
            f"<p>Google email: {google_email}</p>"
            "<p>You can return to the app now.</p>"
            "</body></html>"
        ),
        status_code=200,
    )


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", "8000"))
    uvicorn.run("main:app", host="0.0.0.0", port=port, reload=False)
