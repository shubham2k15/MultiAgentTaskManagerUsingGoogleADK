from __future__ import annotations

import json
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from dotenv import load_dotenv

from task_manager_agent.config import settings


load_dotenv()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def main() -> None:
    print(f"supabase_url={settings.supabase_url or 'NOT_SET'}")
    print(f"project_ref={settings.supabase_project_ref or 'NOT_SET'}")
    print(f"schema={settings.supabase_schema}")

    if not settings.supabase_rest_url or not settings.supabase_key:
        raise SystemExit(
            "SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY is not set. "
            "Update .env with your Supabase credentials and rerun this script."
        )

    payload = {
        "id": "supabase_connection_test",
        "status": "ok",
        "checked_at": utc_now_iso(),
        "project_ref": settings.supabase_project_ref,
        "schema": settings.supabase_schema,
        "source": "verify_supabase.py",
    }

    upsert_url = (
        f"{settings.supabase_rest_url}/debug_checks?"
        f"{urllib.parse.urlencode({'on_conflict': 'id'})}"
    )
    upsert_request = urllib.request.Request(
        upsert_url,
        data=json.dumps(payload, ensure_ascii=True).encode("utf-8"),
        headers={
            **settings.supabase_headers,
            "Prefer": "resolution=merge-duplicates,return=representation",
        },
        method="POST",
    )
    with urllib.request.urlopen(upsert_request) as response:
        response.read()

    read_url = (
        f"{settings.supabase_rest_url}/debug_checks?"
        f"{urllib.parse.urlencode({'select': '*', 'id': 'eq.supabase_connection_test'})}"
    )
    read_request = urllib.request.Request(read_url, headers=settings.supabase_headers, method="GET")
    with urllib.request.urlopen(read_request) as response:
        rows = json.loads(response.read().decode("utf-8"))

    if not rows:
        raise SystemExit("Write did not persist. Row was not found after write.")

    print("write_read_status=success")
    print("table=debug_checks")
    print("row_id=supabase_connection_test")
    print(f"row={json.dumps(rows[0], indent=2, ensure_ascii=True)}")


if __name__ == "__main__":
    main()
