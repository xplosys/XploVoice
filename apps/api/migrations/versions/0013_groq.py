# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Groq as an LLM and speech-to-text provider (M03 catalog).

Groq exposes an OpenAI-compatible API (https://console.groq.com/docs/openai), so it reuses the existing `openai`
chat and transcription adapters with a Groq API key as the bearer token. Model ids are from the production list at
https://console.groq.com/docs/models.

No price is seeded (a platform admin enters it), as for the other commercial models.

Revision ID: 0013_groq
Revises: 0012_google_gemini
"""

from alembic import op

revision = "0013_groq"
down_revision = "0012_google_gemini"
branch_labels = None
depends_on = None

SEED = """
select set_config('app.platform_admin', 'on', true);
insert into ai_providers (key, name, adapter, hosting, kinds, base_url, regions, customer_keys_allowed) values
  ('groq', 'Groq', 'openai', 'cloud', array['llm','stt'], 'https://api.groq.com/openai/v1', array['US'], true)
on conflict (key) do nothing;
insert into ai_models (provider_id, kind, model_key, display_name, languages, streaming, function_calling, context_window)
select p.id, m.kind, m.model_key, m.display_name, '{}', m.streaming, m.function_calling, m.context_window
from ai_providers p, (values
  ('llm', 'openai/gpt-oss-20b', 'GPT-OSS 20B on Groq', true, true, 131072),
  ('llm', 'openai/gpt-oss-120b', 'GPT-OSS 120B on Groq', true, true, 131072),
  ('stt', 'whisper-large-v3-turbo', 'Whisper Large v3 Turbo on Groq', false, false, null::integer)
) as m(kind, model_key, display_name, streaming, function_calling, context_window)
where p.key = 'groq'
on conflict (provider_id, kind, model_key) do nothing;
"""

DOWNGRADE = """
select set_config('app.platform_admin', 'on', true);
update ai_models set status = 'disabled', updated_at = now()
where provider_id = (select id from ai_providers where key = 'groq');
"""


def upgrade() -> None:
    op.execute(SEED)


def downgrade() -> None:
    # Usage, routes and rate cards may reference the models, so they are disabled rather than deleted.
    op.execute(DOWNGRADE)
