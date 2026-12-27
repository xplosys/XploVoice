# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Plivo as a speech-to-text and text-to-speech provider (M03 catalog): Mayna and Koyal.

Plivo's speech API (https://www.plivo.com/docs/models/speech-to-text/api/batch,
https://www.plivo.com/docs/models/text-to-speech/api/stream) is its own, so it gets its own `plivo` adapter. The
customer's key is the Plivo Auth ID and Auth Token, stored as one secret "AUTH_ID:AUTH_TOKEN".

Koyal voices are the documented Hindi and Indian English ones
(https://www.plivo.com/docs/models/text-to-speech/concepts/voices); each voice speaks one language, so Koyal is
listed only for the languages these voices cover. Mayna transcribes 13 Indian languages and English, and Hindi
mixed with English (Hinglish).

No price is seeded (a platform admin enters it), as for the other commercial models.

Revision ID: 0015_plivo
Revises: 0014_groq_tts
"""

import json

from alembic import op

revision = "0015_plivo"
down_revision = "0014_groq_tts"
branch_labels = None
depends_on = None

ADAPTERS_BEFORE = ("openai", "anthropic", "deepgram", "elevenlabs", "sarvam", "piper", "mock")
ADAPTERS = (*ADAPTERS_BEFORE, "plivo")

STT_LANGUAGES = ["hi", "hi-Latn-IN", "en", "en-IN", "as", "bn", "gu", "kn", "ml", "mr", "ne", "or", "pa", "ta", "te"]
TTS_LANGUAGES = ["hi", "hi-Latn-IN", "en", "en-IN", "en-US", "en-GB", "en-AU"]
VOICES = [  # (voice_id, name, language, gender); the first is the default for its language
    ("H25SvwivznBqsIx1R7hX", "Nisha", "Indian English", "female"),
    ("3gVUACYdS3ibtu8qPruB", "Prerna", "Indian English", "female"),
    ("vGOW5Fzss7kzS9IxCObo", "Aarav", "Indian English", "male"),
    ("34AUgJTl9p1TLO99Mc7E", "Karan", "Indian English", "male"),
    ("6uWzc4xFj31t4jNJUaED", "Meera", "Hindi", "female"),
    ("Hiqcy02wuf8a4sCMcdNO", "Ritika", "Hindi", "female"),
    ("OmziUEKO4d83QuGMo3bP", "Aman", "Hindi", "male"),
    ("nzWUWk5ShuIYGSosxESk", "Ishaan", "Hindi", "male"),
]
DEFAULTS = {"H25SvwivznBqsIx1R7hX", "6uWzc4xFj31t4jNJUaED"}


def _voices() -> str:
    return json.dumps(
        [{"id": v, "name": f"{n} ({lang}, {g}{', default' if v in DEFAULTS else ''})"} for v, n, lang, g in VOICES]
    )


def _adapter_check(adapters: tuple[str, ...]) -> str:
    return (
        "alter table ai_providers drop constraint if exists ai_providers_adapter_check;\n"
        "alter table ai_providers add constraint ai_providers_adapter_check check (adapter in ("
        + ", ".join(f"'{a}'" for a in adapters)
        + "));"
    )


def _array(values: list[str]) -> str:
    return "array[" + ", ".join(f"'{v}'" for v in values) + "]"


SEED = f"""
select set_config('app.platform_admin', 'on', true);
{_adapter_check(ADAPTERS)}
insert into ai_providers (key, name, adapter, hosting, kinds, base_url, regions, customer_keys_allowed) values
  ('plivo', 'Plivo', 'plivo', 'cloud', array['stt','tts'], 'https://api.plivo.com/v1', array['IN'], true)
on conflict (key) do nothing;
insert into ai_models (provider_id, kind, model_key, display_name, languages, streaming, function_calling, voices)
select p.id, m.kind, m.model_key, m.display_name, m.languages, false, false, m.voices::jsonb
from ai_providers p, (values
  ('stt', 'mayna-v1', 'Plivo Mayna', {_array(STT_LANGUAGES)}, '[]'),
  ('tts', 'koyal-v1', 'Plivo Koyal', {_array(TTS_LANGUAGES)}, '{_voices()}')
) as m(kind, model_key, display_name, languages, voices)
where p.key = 'plivo'
on conflict (provider_id, kind, model_key) do nothing;
"""

DOWNGRADE = """
select set_config('app.platform_admin', 'on', true);
update ai_models set status = 'disabled', updated_at = now()
where provider_id = (select id from ai_providers where key = 'plivo');
"""


def upgrade() -> None:
    op.execute(SEED)


def downgrade() -> None:
    # Usage, routes and rate cards may reference the models, so they are disabled rather than deleted; the provider
    # row stays, so the adapter check keeps allowing 'plivo'.
    op.execute(DOWNGRADE)
