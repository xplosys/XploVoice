# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Caller recognition: an organisation's directory of callers by phone number, so a returning caller is greeted
by name, and the caller's name on each call record. A name is saved when a caller tells the agent on a call
(the save_caller_name step), and is otherwise looked up from the organisation's leads and campaign contacts.

FORCE RLS like every tenant table. One row per number per organisation.

Revision ID: 0007_callers
Revises: 0006_telephony
"""

from alembic import op

revision = "0007_callers"
down_revision = "0006_telephony"
branch_labels = None
depends_on = None

UPGRADE = r"""
create table callers (
  id uuid primary key default gen_random_uuid(),
  tenant_id uuid not null references tenants(id) on delete cascade,
  phone text not null check (phone ~ '^\+[1-9][0-9]{6,14}$'),
  name text not null check (length(name) between 1 and 120),
  source text not null default 'call' check (source in ('call', 'manual')),
  first_call_id uuid,
  last_call_id uuid,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (tenant_id, phone)
);
alter table callers enable row level security;
alter table callers force row level security;
create policy callers_tenant on callers using (tenant_id = app_tenant_id()) with check (tenant_id = app_tenant_id());

alter table calls add column caller_name text check (caller_name is null or length(caller_name) between 1 and 120);

do $$
begin
  if exists (select 1 from pg_roles where rolname = 'xplovoice_app') then
    grant select, insert, update on callers to xplovoice_app;
  end if;
end $$;
"""

DOWNGRADE = """
alter table calls drop column if exists caller_name;
drop table if exists callers;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
