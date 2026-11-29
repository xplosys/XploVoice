# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Google Gemini as an LLM provider (M03 catalog), with Gemini 3.5 Flash-Lite.

Gemini is reached through Google's OpenAI-compatible endpoint
(https://ai.google.dev/gemini-api/docs/openai), so it reuses the existing `openai` chat adapter with a Gemini API
key as the bearer token. Model id from https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite.

No price is seeded (a platform admin enters it), as for the other commercial models.

Revision ID: 0012_google_gemini
Revises: 0011_sarvam_bulbul_v3
"""

from alembic import op

revision = "0012_google_gemini"
down_revision = "0011_sarvam_bulbul_v3"
branch_labels = None
depends_on = None

SEED = """
select set_config('app.platform_admin', 'on', true);
insert into ai_providers (key, name, adapter, hosting, kinds, base_url, regions, customer_keys_allowed) values
  ('google', 'Google Gemini', 'openai', 'cloud', array['llm'],
   'https://generativelanguage.googleapis.com/v1beta/openai', array['US'], true)
on conflict (key) do nothing;
insert into ai_models (provider_id, kind, model_key, display_name, languages, streaming, function_calling, context_window)
select p.id, 'llm', 'gemini-3.5-flash-lite', 'Gemini 3.5 Flash-Lite', '{}', true, true, 1048576
from ai_providers p where p.key = 'google'
on conflict (provider_id, kind, model_key) do nothing;
"""

DOWNGRADE = """
select set_config('app.platform_admin', 'on', true);
update ai_models set status = 'disabled', updated_at = now()
where provider_id = (select id from ai_providers where key = 'google');
"""


def upgrade() -> None:
    op.execute(SEED)


def downgrade() -> None:
    # Usage, routes and rate cards may reference the model, so it is disabled rather than deleted.
    op.execute(DOWNGRADE)
