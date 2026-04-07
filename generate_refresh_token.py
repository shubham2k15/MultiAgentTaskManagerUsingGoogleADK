from __future__ import annotations

import os

from dotenv import load_dotenv
from google_auth_oauthlib.flow import InstalledAppFlow


SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/tasks",
]

REDIRECT_HOST = "localhost"


def _get_redirect_uri() -> str:
    redirect_port = int(os.getenv("GOOGLE_OAUTH_REDIRECT_PORT", "8083"))
    return os.getenv(
        "GOOGLE_OAUTH_REDIRECT_URI",
        f"http://{REDIRECT_HOST}:{redirect_port}/",
    ).strip()


def main() -> None:
    load_dotenv()
    oauth_client_type = os.getenv("GOOGLE_OAUTH_CLIENT_TYPE", "installed").strip().lower()
    redirect_uri = _get_redirect_uri()
    if not redirect_uri:
        raise RuntimeError("GOOGLE_OAUTH_REDIRECT_URI must not be empty.")
    if not redirect_uri.startswith("http://localhost:") and not redirect_uri.startswith("http://127.0.0.1:"):
        raise RuntimeError(
            "generate_refresh_token.py only supports local callback URIs. "
            "Set GOOGLE_OAUTH_REDIRECT_URI to a localhost URL such as "
            "http://localhost:8081/ and register that exact URI in Google Cloud Console."
        )
    if not redirect_uri.endswith("/"):
        raise RuntimeError(
            "GOOGLE_OAUTH_REDIRECT_URI must end with '/'. "
            f"Received: {redirect_uri}"
        )

    try:
        host_and_port = redirect_uri.removeprefix("http://").rstrip("/")
        redirect_host, redirect_port_text = host_and_port.split(":", maxsplit=1)
        redirect_port = int(redirect_port_text)
    except ValueError as exc:
        raise RuntimeError(
            "GOOGLE_OAUTH_REDIRECT_URI must look like http://localhost:8081/."
        ) from exc

    client_id = os.getenv("GOOGLE_CLIENT_ID")
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise RuntimeError(
            "Missing GOOGLE_CLIENT_ID or GOOGLE_CLIENT_SECRET in .env. "
            "Set both values before generating a refresh token."
        )

    if oauth_client_type not in {"installed", "web"}:
        raise RuntimeError(
            "GOOGLE_OAUTH_CLIENT_TYPE must be either 'web' or 'installed'. "
            f"Received: {oauth_client_type}"
        )

    client_config = {
        oauth_client_type: {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [redirect_uri],
        }
    }

    print("Requesting Google OAuth consent for Calendar + Tasks.")
    print(f"Authorized redirect URI must include: {redirect_uri}")
    print(f"OAuth client type: {oauth_client_type}")
    if oauth_client_type == "web":
        print(
            "Register this exact URI under Authorized redirect URIs in Google Cloud Console."
        )
    else:
        print("Desktop client selected for local development.")
    print("If a browser does not open automatically, use the printed URL.")
    flow = InstalledAppFlow.from_client_config(client_config, SCOPES)
    try:
        creds = flow.run_local_server(
            host=REDIRECT_HOST,
            port=redirect_port,
            access_type="offline",
            prompt="consent",
            open_browser=True,
            authorization_prompt_message="Open this URL in your browser:\n{url}\n",
            success_message="Authorization received. You can close this tab.",
        )
    except OSError as exc:
        raise RuntimeError(
            f"Could not start the local OAuth callback server on {redirect_uri}. "
            "Either free that port or set GOOGLE_OAUTH_REDIRECT_PORT in .env to a "
            "different fixed port and register the matching redirect URI in Google "
            f"Cloud Console. Original error: {exc}"
        ) from exc

    if not creds.refresh_token:
        raise RuntimeError(
            "Google did not return a refresh token. "
            "Make sure you used prompt=consent and an OAuth Desktop client."
        )

    print("\nNew Google refresh token:\n")
    print(creds.refresh_token)
    print(
        "\nFor the multi-user app flow, connect this Google account through the agent with:\n"
        "Connect my Google account. My email is you@example.com and my refresh token is ...\n"
        "\nOnly put this value in .env if you intentionally want one shared fallback account."
    )


if __name__ == "__main__":
    main()
