create table if not exists public.google_oauth_connections (
  id text primary key,
  user_id text not null unique,
  google_email text,
  refresh_token text not null,
  access_token text,
  token_expiry text,
  scopes jsonb default '[]'::jsonb,
  connected_at timestamptz default now(),
  updated_at timestamptz default now()
);

create table if not exists public.oauth_states (
  id text primary key,
  state text not null unique,
  user_id text not null,
  session_id text,
  redirect_to text,
  created_at timestamptz default now()
);

create table if not exists public.calendar_events (
  id text primary key,
  user_id text not null,
  google_email text,
  entity_type text,
  event_id text not null,
  summary text,
  summary_lower text,
  status text,
  deleted boolean default false,
  html_link text,
  location text,
  location_lower text,
  description text,
  start jsonb,
  "end" jsonb,
  start_value text,
  start_date text,
  end_value text,
  end_date text,
  updated text,
  updated_at text,
  synced_at timestamptz default now()
);

create table if not exists public.google_tasks (
  id text primary key,
  user_id text not null,
  google_email text,
  entity_type text,
  task_id text not null,
  tasklist_id text,
  title text,
  title_lower text,
  status text,
  deleted boolean default false,
  due text,
  due_date text,
  notes text,
  completed text,
  updated text,
  updated_at text,
  parent text,
  position text,
  web_view_link text,
  synced_at timestamptz default now()
);

create table if not exists public.workflow_logs (
  id text primary key,
  workflow_id text not null unique,
  user_id text not null,
  google_email text,
  workflow_type text,
  user_request text,
  summary text,
  metadata jsonb default '{}'::jsonb,
  created_at timestamptz default now(),
  updated_at timestamptz default now()
);

create table if not exists public.debug_checks (
  id text primary key,
  status text,
  checked_at timestamptz,
  project_ref text,
  schema text,
  source text
);

alter table public.calendar_events add column if not exists user_id text;
alter table public.calendar_events add column if not exists google_email text;
alter table public.calendar_events add column if not exists updated_at text;

alter table public.google_tasks add column if not exists user_id text;
alter table public.google_tasks add column if not exists google_email text;
alter table public.google_tasks add column if not exists updated_at text;

alter table public.workflow_logs add column if not exists user_id text;
alter table public.workflow_logs add column if not exists google_email text;
alter table public.workflow_logs add column if not exists updated_at timestamptz default now();

create index if not exists idx_google_oauth_connections_user_id on public.google_oauth_connections (user_id);
create index if not exists idx_google_oauth_connections_google_email on public.google_oauth_connections (google_email);
create index if not exists idx_oauth_states_state on public.oauth_states (state);
create index if not exists idx_oauth_states_user_id on public.oauth_states (user_id);
create index if not exists idx_calendar_events_user_id on public.calendar_events (user_id);
create index if not exists idx_calendar_events_start_date on public.calendar_events (start_date);
create index if not exists idx_calendar_events_summary_lower on public.calendar_events (summary_lower);
create index if not exists idx_google_tasks_user_id on public.google_tasks (user_id);
create index if not exists idx_google_tasks_due_date on public.google_tasks (due_date);
create index if not exists idx_google_tasks_title_lower on public.google_tasks (title_lower);
create index if not exists idx_workflow_logs_user_id on public.workflow_logs (user_id);
create index if not exists idx_workflow_logs_workflow_type on public.workflow_logs (workflow_type);
