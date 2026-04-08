# Multi-Agent Task Manager with Google ADK

This project is a Google ADK app that:

- uses a primary coordinator agent plus Calendar, Tasks, and Memory specialist sub-agents
- uses direct Google Calendar and Google Tasks tools for each end user
- stores structured records in Supabase
- lets the agent query Supabase through MCP-backed Supabase tools
- supports user-scoped Google account connections stored in Supabase
- is prepared for local ADK use and Cloud Run deployment through a custom FastAPI app

## Architecture

- `task_manager_agent/agent.py`
  - exports `root_agent` for `adk run`, `adk web`, and `adk api_server`
- `task_manager_agent/tools.py`
  - direct Google Calendar and Google Tasks tool functions
- `task_manager_agent/persistence.py`
  - Supabase persistence for workflow logs, cached task or event state, and per-user Google token records
- `task_manager_agent/config.py`
  - environment-backed settings for the ADK app
- `task_manager_agent/google_workspace.py`
  - per-user Google Calendar and Google Tasks service builders

## Required env vars

Create a `.env` file with:

```env
ADK_APP_NAME=task_manager_agent
ADK_MODEL=gemini-2.5-flash
ENABLE_SUPABASE_MCP=TRUE
ALLOW_SHARED_GOOGLE_ACCOUNT_FALLBACK=FALSE

GOOGLE_GENAI_USE_VERTEXAI=TRUE
GOOGLE_CLOUD_PROJECT=your_gcp_project_id
GOOGLE_CLOUD_LOCATION=global

GOOGLE_CLIENT_ID=your_google_oauth_client_id
GOOGLE_CLIENT_SECRET=your_google_oauth_client_secret
GOOGLE_REFRESH_TOKEN=
GOOGLE_OAUTH_CLIENT_TYPE=web
GOOGLE_OAUTH_REDIRECT_PORT=8081
GOOGLE_OAUTH_REDIRECT_URI=http://localhost:8081/
APP_BASE_URL=http://localhost:8000
GOOGLE_CALENDAR_ID=primary
GOOGLE_TASKLIST_ID=@default
GOOGLE_USER_TIMEZONE=Asia/Kolkata

SUPABASE_URL=https://your-project-ref.supabase.co
SUPABASE_SERVICE_ROLE_KEY=your_supabase_service_role_key
SUPABASE_PROJECT_REF=your_project_ref
SUPABASE_SCHEMA=public
```

Use `ALLOW_SHARED_GOOGLE_ACCOUNT_FALLBACK=TRUE` only if you intentionally want one shared admin Google account from `.env`. Leave it `FALSE` for multi-user deployments.
This README assumes Vertex AI mode for Gemini access. Make sure the Vertex AI API is enabled in your GCP project and that local credentials are available through Application Default Credentials.

## Local setup

1. Install Python dependencies:

```powershell
pip install -r requirements.txt
```

2. Configure Vertex AI access for local development:

```powershell
gcloud auth application-default login
```

Set these in `.env`:

- `GOOGLE_GENAI_USE_VERTEXAI=TRUE`
- `GOOGLE_CLOUD_PROJECT`
- `GOOGLE_CLOUD_LOCATION`

Your GCP project should have Vertex AI enabled, and the authenticated identity should be allowed to use it.

3. Configure Supabase credentials in `.env`:

- `SUPABASE_URL`
- `SUPABASE_SERVICE_ROLE_KEY`
- `SUPABASE_PROJECT_REF`
- `SUPABASE_ACCESS_TOKEN` if you want hosted Supabase MCP querying

Before starting the app, create the required tables in your Supabase project by running [`supabase_schema.sql`](/c:/Users/SHUBHAM/Downloads/adk_proj/adk_agent_project/supabase_schema.sql).

4. Verify Supabase:

```powershell
python verify_supabase.py
```

5. Start the local API server:

```powershell
python main.py
```

Optional local chat UI:

```powershell
adk web .
```

Primary local runner:

```powershell
adk run task_manager_agent
```

## Multi-User Google Connection

Each ADK user is now expected to connect their own Google account.

The agent exposes these account tools:

- `get_google_oauth_login_url`
- `save_google_account`
- `get_google_account_status`
- `disconnect_google_account`

Supported user flow:

1. The user asks the agent to connect their Google account.
2. The agent calls `get_google_oauth_login_url` and returns a browser sign-in URL.
3. The user signs in with Google.
4. The hosted callback stores that user's refresh token in Supabase.
5. All later Calendar/Tasks actions run under that user's Google account.
6. Cached events, tasks, and workflow logs are all stored with `user_id` so users do not mix.

## Google OAuth Note

This app requests both Google Workspace scopes below through the same refresh token:

- `openid`
- `https://www.googleapis.com/auth/userinfo.email`
- `https://www.googleapis.com/auth/userinfo.profile`
- `https://www.googleapis.com/auth/calendar`
- `https://www.googleapis.com/auth/tasks`

When generating a refresh token with `generate_refresh_token.py`, the helper script uses a callback URL from `.env`:

- `http://localhost:8081/` by default
- or the exact value of `GOOGLE_OAUTH_REDIRECT_URI` if you override it in `.env`

If Google shows `redirect_uri_mismatch`, `unauthorized_client`, or says the app does not comply with OAuth 2.0 policy:

- for local token generation, a `Web application` client is recommended when you plan to deploy to Cloud Run
- register your local callback URI in Google Cloud Console
- add the exact local callback URL above to `Authorized redirect URIs` in Google Cloud Console
- keep the URI fixed between Google Cloud Console and your local `.env`

For this hosted flow, also register:

- `http://localhost:8000/oauth/google/callback` for local testing
- `https://YOUR_CLOUD_RUN_URL/oauth/google/callback` for production

If you see `invalid_scope`, your `GOOGLE_REFRESH_TOKEN` was probably created without both scopes, or with a different OAuth client. Regenerate the refresh token using the same `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` that are in `.env`, and grant both scopes.

## Cloud Run Deployment

The app is prepared for Cloud Run in a multi-user mode:

- user-scoped Google tokens are stored in Supabase
- cached tasks, events, and workflow logs are stored with `user_id`
- shared-account fallback can be disabled

Suggested deployment steps:

1. Load your environment values.
2. Create a dedicated Cloud Run service account.
3. Grant at least `roles/aiplatform.user`.
4. Build and deploy to Cloud Run:

```powershell
gcloud run deploy task-manager-agent --source . --region=europe-west1 --service-account=$SERVICE_ACCOUNT --allow-unauthenticated
```

This repo now avoids depending on one hardcoded personal Google account by default.
Set `APP_BASE_URL=https://YOUR_CLOUD_RUN_URL` in Cloud Run so `get_google_oauth_login_url` produces the correct browser sign-in link.

## Example prompts

- `Create a Google Calendar event for tomorrow at 8pm for dinner. Add 5 tasks for the event.`
- `Tell me if any event is there for tomorrow.`
- `Cancel tomorrow 8pm dinner event.`
- `Move the dinner event to 9pm tomorrow and update the related tasks.`
- `Connect my Google account.`
- `Show my Google account connection status.`

## Notes

- Calendar and Tasks are the live source of truth.
- Supabase stores structured workflow logs, user account connections, and cached item state.
- Supabase MCP tools are available to the agent when `ENABLE_SUPABASE_MCP=TRUE`.
- The required ADK application code now lives only under `task_manager_agent/`.
- Copy `.env.example` to `.env` as the fastest starting point.
