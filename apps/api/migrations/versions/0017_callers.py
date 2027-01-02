# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Caller recognition: an organisation's directory of callers by phone number, so a returning caller is greeted
by name, and the caller's name on each call record. A name is saved when a caller tells the agent on a call
(the save_caller_name step), and is otherwise looked up from the organisation's leads and campaign contacts.

FORCE RLS like every tenant table. One row per number per organisation. Purging a call's content (retention,
deletion requests) also clears its caller name, and a completed deletion request removes the number's directory
entry.

Revision ID: 0017_callers
Revises: 0016_audit_chain_head
"""

from alembic import op

revision = "0017_callers"
down_revision = "0016_audit_chain_head"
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
    grant select, insert, update, delete on callers to xplovoice_app;
  end if;
  if exists (select 1 from pg_roles where rolname = 'xplovoice_definer') then
    grant update (caller_name) on calls to xplovoice_definer;
  end if;
end $$;

-- Same as 0008, and also clears the caller's name.
create or replace function purge_call_content(p_call uuid) returns boolean
language plpgsql security definer set search_path = public as $$
declare
  t uuid := app_tenant_id();
  c record;
begin
  if t is null then
    raise exception 'no tenant context';
  end if;
  select id, direction, from_number, to_number, content_purged_at into c
    from calls where id = p_call and tenant_id = t;
  if not found then
    return false;
  end if;
  if exists (
    select 1 from legal_holds h where h.tenant_id = t and h.released_at is null and (
      h.scope = 'all' or (h.scope = 'call' and h.call_id = p_call)
      or (h.scope = 'phone' and h.phone in (c.from_number, c.to_number)))
  ) then
    raise exception 'legal_hold' using errcode = 'P0001';
  end if;
  delete from transcript_segments where tenant_id = t and call_id = p_call;
  update call_events set data = '{"purged": true}'::jsonb where tenant_id = t and call_id = p_call;
  update tool_executions set input = '{}'::jsonb, result = null, error = null
    where tenant_id = t and call_id = p_call;
  update calls set content_purged_at = now(), caller_name = null,
    from_number = case when direction = 'inbound' then null else from_number end,
    to_number = case when direction = 'outbound' then null else to_number end
    where tenant_id = t and id = p_call;
  return true;
end $$;
"""


def _downgrade() -> str:
    import importlib.util
    import pathlib

    spec = importlib.util.spec_from_file_location("m0008", pathlib.Path(__file__).with_name("0008_healthcare.py"))
    m = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(m)  # type: ignore[union-attr]
    purge = m.UPGRADE[m.UPGRADE.index("create or replace function purge_call_content") :].split("end $$;")[0]
    return purge + "end $$;\nalter table calls drop column if exists caller_name;\ndrop table if exists callers;\n"


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(_downgrade())
