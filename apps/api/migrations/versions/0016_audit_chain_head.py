# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Audit chain head lookup that row-level security cannot hide (M23).

audit.record links each event to the previous one in its chain by reading the newest event_hash. That read went
through RLS: platform-chain rows (tenant_id null) are visible only to platform admins, so an event written for the
platform chain by anyone else (a failed sign-in, which has no user yet) found no previous event and stored a null
prev_hash, a break the readiness check then reports. `audit_chain_head` returns only that one hash, as the other
narrow lookups do: SECURITY DEFINER, owned by the BYPASSRLS definer role, fixed search_path. It answers for the
platform chain and the caller's own tenant chain only (any chain for a platform admin), so it reveals nothing about
other organisations.

Revision ID: 0016_audit_chain_head
Revises: 0015_plivo
"""

from alembic import op

revision = "0016_audit_chain_head"
down_revision = "0015_plivo"
branch_labels = None
depends_on = None

UPGRADE = r"""
create or replace function audit_chain_head(p_tenant uuid)
returns text language sql stable security definer set search_path = public as $$
  select a.event_hash from audit_log a
  where a.tenant_id is not distinct from p_tenant
    and (p_tenant is null or p_tenant = app_tenant_id() or app_platform_admin())
  order by a.id desc limit 1
$$;
revoke execute on function audit_chain_head(uuid) from public;
do $$
begin
  if exists (select 1 from pg_roles where rolname = 'xplovoice_definer') then
    grant select (id, tenant_id, event_hash) on audit_log to xplovoice_definer;
    alter function audit_chain_head(uuid) owner to xplovoice_definer;
  end if;
  if exists (select 1 from pg_roles where rolname = 'xplovoice_app') then
    grant execute on function audit_chain_head(uuid) to xplovoice_app;
  end if;
end $$;
"""

DOWNGRADE = r"""
drop function if exists audit_chain_head(uuid);
do $$
begin
  if exists (select 1 from pg_roles where rolname = 'xplovoice_definer') then
    revoke select (id, tenant_id, event_hash) on audit_log from xplovoice_definer;
  end if;
end $$;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
