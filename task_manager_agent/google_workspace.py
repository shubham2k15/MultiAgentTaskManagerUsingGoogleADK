from __future__ import annotations

import json
import os
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from task_manager_agent.config import settings
from task_manager_agent.persistence import repository


GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"
IDENTITY_SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
]
CALENDAR_SCOPES = ["https://www.googleapis.com/auth/calendar"]
TASKS_SCOPES = ["https://www.googleapis.com/auth/tasks"]
WORKSPACE_SCOPES = IDENTITY_SCOPES + CALENDAR_SCOPES + TASKS_SCOPES


def build_google_connection_key(user_id: str, session_id: str = "") -> str:
    normalized_user_id = (user_id or "").strip()
    normalized_session_id = (session_id or "").strip()
    if normalized_session_id:
        return f"{normalized_user_id}::session::{normalized_session_id}"
    return normalized_user_id


def _apply_workspace_env() -> None:
    os.environ.update(settings.sanitized_env)


def _build_credentials_from_refresh_token(refresh_token: str) -> Credentials:
    _apply_workspace_env()
    if not settings.has_google_oauth_client:
        raise RuntimeError(
            "Google OAuth client credentials are missing. "
            "Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET."
        )
    credentials = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri=GOOGLE_TOKEN_URI,
        client_id=settings.google_client_id,
        client_secret=settings.google_client_secret,
        scopes=WORKSPACE_SCOPES,
    )
    try:
        credentials.refresh(Request())
    except RefreshError as exc:
        message = str(exc)
        if "invalid_scope" in message:
            raise RuntimeError(
                "Google OAuth refresh failed with invalid_scope. "
                "The refresh token must include both Calendar and Tasks scopes."
            ) from exc
        if "unauthorized_client" in message:
            raise RuntimeError(
                "Google OAuth refresh failed with unauthorized_client. "
                "Use the same GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET that created the refresh token."
            ) from exc
        raise RuntimeError(f"Google OAuth refresh failed: {message}") from exc
    return credentials


def store_google_account_connection(connection_key: str, google_email: str, refresh_token: str) -> dict[str, Any]:
    credentials = _build_credentials_from_refresh_token(refresh_token)
    repository.save_google_connection(
        user_id=connection_key,
        google_email=google_email,
        refresh_token=refresh_token,
        access_token=credentials.token or "",
        expiry=credentials.expiry.isoformat() if credentials.expiry else "",
        scopes=list(credentials.scopes or WORKSPACE_SCOPES),
    )
    return {
        "user_id": connection_key,
        "google_email": google_email,
        "token_expiry": credentials.expiry.isoformat() if credentials.expiry else "",
        "scopes": list(credentials.scopes or WORKSPACE_SCOPES),
    }


def remove_google_account_connection(connection_key: str) -> None:
    repository.delete_google_connection(connection_key)


def get_google_account_connection(connection_key: str) -> dict[str, Any] | None:
    return repository.get_google_connection(connection_key)


def get_google_oauth_authorization_url(*, user_id: str, session_id: str = "", redirect_to: str = "") -> str:
    if not settings.has_google_oauth_client:
        raise RuntimeError(
            "Google OAuth client credentials are missing. "
            "Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET."
        )
    base_url = settings.app_base_url or settings.cloud_run_service_url
    if not base_url:
        raise RuntimeError(
            "APP_BASE_URL is not configured. "
            "Set APP_BASE_URL to your local or Cloud Run service URL."
        )
    state = repository.create_oauth_state(user_id=user_id, session_id=session_id, redirect_to=redirect_to)
    params = {
        "client_id": settings.google_client_id or "",
        "redirect_uri": settings.effective_google_oauth_redirect_uri,
        "response_type": "code",
        "scope": " ".join(WORKSPACE_SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
    }
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(params)


def exchange_google_oauth_code(*, code: str, state: str) -> dict[str, Any]:
    if not settings.has_google_oauth_client:
        raise RuntimeError(
            "Google OAuth client credentials are missing. "
            "Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET."
        )
    state_record = repository.get_oauth_state(state)
    if not state_record:
        raise RuntimeError(
            f"OAuth state is invalid or expired. Please start sign-in again and use the new link within "
            f"{settings.google_oauth_state_ttl_minutes} minutes."
        )

    payload = urllib.parse.urlencode(
        {
            "code": code,
            "client_id": settings.google_client_id or "",
            "client_secret": settings.google_client_secret or "",
            "redirect_uri": settings.effective_google_oauth_redirect_uri,
            "grant_type": "authorization_code",
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        GOOGLE_TOKEN_URI,
        data=payload,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request) as response:
            token_payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        details = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Google token exchange failed ({exc.code}): {details}") from exc

    refresh_token = token_payload.get("refresh_token")
    if not refresh_token:
        raise RuntimeError(
            "Google did not return a refresh token. "
            "Make sure prompt=consent is used and this is the first consent or a forced reconnection."
        )

    access_token = token_payload.get("access_token", "")
    userinfo_request = urllib.request.Request(
        "https://openidconnect.googleapis.com/v1/userinfo",
        headers={"Authorization": f"Bearer {access_token}"},
        method="GET",
    )
    with urllib.request.urlopen(userinfo_request) as response:
        userinfo = json.loads(response.read().decode("utf-8"))

    google_email = str(userinfo.get("email", "") or "")
    user_id = str(state_record.get("user_id", "") or "")
    if not user_id:
        raise RuntimeError("OAuth state is missing the target user.")

    connection_key = build_google_connection_key(user_id=user_id, session_id=str(state_record.get("session_id", "") or ""))
    store_google_account_connection(
        connection_key=connection_key,
        google_email=google_email,
        refresh_token=refresh_token,
    )
    repository.delete_oauth_state(state)
    return {
        "status": "connected",
        "user_id": user_id,
        "connection_key": connection_key,
        "google_email": google_email,
        "redirect_to": state_record.get("redirect_to", ""),
    }


def _get_user_refresh_token(connection_key: str) -> tuple[str, str]:
    connection = get_google_account_connection(connection_key)
    if connection and connection.get("refresh_token"):
        return str(connection["refresh_token"]), str(connection.get("google_email", "") or "")
    if settings.allow_shared_google_account_fallback and settings.google_refresh_token:
        return settings.google_refresh_token, ""
    raise RuntimeError(
        "No Google account is connected for this session. "
        "Use `save_google_account` with your Google email and refresh token first."
    )


def _build_credentials_for_user(connection_key: str) -> tuple[Credentials, str]:
    refresh_token, google_email = _get_user_refresh_token(connection_key)
    credentials = _build_credentials_from_refresh_token(refresh_token)
    connection = get_google_account_connection(connection_key)
    if connection:
        repository.update_google_connection_tokens(
            user_id=str(connection.get("user_id", "") or connection_key),
            access_token=credentials.token or "",
            expiry=credentials.expiry.isoformat() if credentials.expiry else "",
        )
    return credentials, google_email


def get_calendar_service(connection_key: str):
    credentials, _ = _build_credentials_for_user(connection_key)
    return build("calendar", "v3", credentials=credentials, cache_discovery=False)


def get_tasks_service(connection_key: str):
    credentials, _ = _build_credentials_for_user(connection_key)
    return build("tasks", "v1", credentials=credentials, cache_discovery=False)


def get_google_user_profile(connection_key: str, *, user_id: str = "") -> dict[str, Any]:
    connection = get_google_account_connection(connection_key)
    if not connection:
        return {
            "connected": False,
            "user_id": user_id or connection_key,
            "connection_key": connection_key,
        }
    return {
        "connected": True,
        "user_id": user_id or connection_key,
        "connection_key": connection_key,
        "google_email": connection.get("google_email", ""),
        "token_expiry": connection.get("token_expiry", ""),
        "scopes": connection.get("scopes", []),
    }


def serialize_google_user_profile(connection_key: str, *, user_id: str = "") -> str:
    return json.dumps(get_google_user_profile(connection_key, user_id=user_id), indent=2, ensure_ascii=True)
