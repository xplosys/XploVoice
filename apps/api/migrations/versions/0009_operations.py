# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Phase 9: production hardening (M18 observability and operations, ADR-0012).

ops_backup_runs: one append-only row per encrypted backup and per restore drill, with the checks the drill ran.
ops_check_runs: one append-only row per production readiness (preflight) run started from the admin console.
Both are platform tables with no tenant data: only platform admins read them through the API, the backup role
writes backup rows, and nobody can change or delete a row.

The backup role (xplovoice_backup, created by infra/compose/postgres-init.sql) reads every table for pg_dump; it
is granted insert here only if it exists, so this migration also runs where backups are not set up yet.

Revision ID: 0009_operations
Revises: 0008_healthcare
"""

from alembic import op

revision = "0009_operations"
down_revision = "0008_healthcare"
branch_labels = None
depends_on = None

UPGRADE = """
create table ops_backup_runs (
  id uuid primary key default gen_random_uuid(),
  kind text not null check (kind in ('backup', 'restore_drill')),
  status text not null check (status in ('succeeded', 'failed')),
  started_at timestamptz not null,
  finished_at timestamptz not null default now(),
  file_name text,
  size_bytes bigint,
  sha256 text check (sha256 is null or sha256 ~ '^[0-9a-f]{64}$'),
  alembic_revision text,
  tables_count integer,
  rows_count bigint,
  details jsonb not null default '{}',
  error text,
  environment text not null,
  commit_sha text not null default 'unknown'
);
create index on ops_backup_runs (kind, finished_at desc);

create table ops_check_runs (
  id uuid primary key default gen_random_uuid(),
  created_at timestamptz not null default now(),
  passed boolean not null,
  blocking_failures integer not null default 0,
  results jsonb not null,
  environment text not null,
  commit_sha text not null default 'unknown',
  run_by_user_id uuid references users (id),
  reason text not null check (length(reason) between 5 and 500)
);
create index on ops_check_runs (created_at desc);

alter table ops_backup_runs enable row level security;
alter table ops_backup_runs force row level security;
create policy ops_backup_admin_read on ops_backup_runs for select using (app_platform_admin());
alter table ops_check_runs enable row level security;
alter table ops_check_runs force row level security;
create policy ops_check_admin_read on ops_check_runs for select using (app_platform_admin());
create policy ops_check_admin_insert on ops_check_runs for insert with check (app_platform_admin());

grant select on ops_backup_runs to xplovoice_app;
grant select on alembic_version to xplovoice_app;  -- the readiness check compares it with the release
grant select, insert on ops_check_runs to xplovoice_app;
do $$
begin
  if exists (select 1 from pg_roles where rolname = 'xplovoice_backup') then
    grant select, insert on ops_backup_runs to xplovoice_backup;
  end if;
end $$;
"""

DOWNGRADE = """
drop table if exists ops_check_runs;
drop table if exists ops_backup_runs;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
