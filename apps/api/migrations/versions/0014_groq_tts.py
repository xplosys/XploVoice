# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Groq text-to-speech (M03 catalog): Canopy Labs Orpheus English and Arabic (Saudi).

Groq's speech endpoint is OpenAI-compatible (POST /audio/speech, WAV only), so the existing `openai` speech adapter
is reused; it splits text into the 200-character pieces Groq accepts. Model ids and voices are from
https://console.groq.com/docs/text-to-speech/orpheus. Groq lists both models as preview models.

No price is seeded (a platform admin enters it), as for the other commercial models.

Revision ID: 0014_groq_tts
Revises: 0013_groq
"""

import json

from alembic import op

revision = "0014_groq_tts"
down_revision = "0013_groq"
branch_labels = None
depends_on = None

ENGLISH_VOICES = [("troy", "M"), ("austin", "M"), ("daniel", "M"), ("autumn", "F"), ("diana", "F"), ("hannah", "F")]
ARABIC_VOICES = [("abdullah", "M"), ("fahad", "M"), ("sultan", "M"), ("lulwa", "F"), ("noura", "F"), ("aisha", "F")]


def _voices(voices: list[tuple[str, str]]) -> str:
    return json.dumps(
        [
            {"id": v, "name": f"{v.capitalize()} ({'male' if g == 'M' else 'female'}{', default' if i == 0 else ''})"}
            for i, (v, g) in enumerate(voices)
        ]
    )


SEED = f"""
select set_config('app.platform_admin', 'on', true);
update ai_providers set kinds = array_append(kinds, 'tts'), updated_at = now()
where key = 'groq' and not ('tts' = any(kinds));
insert into ai_models (provider_id, kind, model_key, display_name, languages, streaming, function_calling, voices)
select p.id, 'tts', m.model_key, m.display_name, m.languages, false, false, m.voices::jsonb
from ai_providers p, (values
  ('canopylabs/orpheus-v1-english', 'Orpheus English on Groq', array['en'], '{_voices(ENGLISH_VOICES)}'),
  ('canopylabs/orpheus-arabic-saudi', 'Orpheus Arabic (Saudi) on Groq', array['ar'], '{_voices(ARABIC_VOICES)}')
) as m(model_key, display_name, languages, voices)
where p.key = 'groq'
on conflict (provider_id, kind, model_key) do nothing;
"""

DOWNGRADE = """
select set_config('app.platform_admin', 'on', true);
update ai_models set status = 'disabled', updated_at = now()
where kind = 'tts' and provider_id = (select id from ai_providers where key = 'groq');
"""


def upgrade() -> None:
    op.execute(SEED)


def downgrade() -> None:
    # Usage, routes and rate cards may reference the models, so they are disabled rather than deleted.
    op.execute(DOWNGRADE)
