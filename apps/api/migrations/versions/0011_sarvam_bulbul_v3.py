# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Sarvam AI Bulbul v3 text-to-speech model (M03 catalog).

Sarvam's API reference (https://docs.sarvam.ai/api-reference/text-to-speech/convert) now documents only two
`model` values: `bulbul:v3` and `bulbul:v4-flash`. Older ids such as `bulbul:v2` are rejected with 400, so this
adds `bulbul:v3` with its documented speakers as the supported alternative to v4 Flash. Speakers are not shared
between models: v3 uses plain names (default "shubh"), v4 Flash uses personas.

No price is seeded (a platform admin enters it), as for the other commercial models.

Revision ID: 0011_sarvam_bulbul_v3
Revises: 0010_sarvam_bulbul_v4_flash
"""

import json

from alembic import op

revision = "0011_sarvam_bulbul_v3"
down_revision = "0010_sarvam_bulbul_v4_flash"
branch_labels = None
depends_on = None

MODEL_KEY = "bulbul:v3"
LANGUAGES = [
    "hi-IN",
    "hi-Latn-IN",
    "en-IN",
    "bn-IN",
    "gu-IN",
    "kn-IN",
    "ml-IN",
    "mr-IN",
    "od-IN",
    "pa-IN",
    "ta-IN",
    "te-IN",
]
# Documented bulbul:v3 speakers; "shubh" (the API default) first.
SPEAKERS = [
    "shubh",
    "aditya",
    "ritu",
    "priya",
    "neha",
    "rahul",
    "pooja",
    "rohan",
    "simran",
    "kavya",
    "amit",
    "dev",
    "ishita",
    "shreya",
    "ratan",
    "varun",
    "manan",
    "sumit",
    "roopa",
    "kabir",
    "aayan",
    "ashutosh",
    "advait",
    "anand",
    "tanya",
    "tarun",
    "sunny",
    "mani",
    "gokul",
    "vijay",
    "shruti",
    "suhani",
    "mohit",
    "kavitha",
    "rehan",
    "soham",
    "rupali",
]

SEED = f"""
select set_config('app.platform_admin', 'on', true);
insert into ai_models (provider_id, kind, model_key, display_name, languages, streaming, function_calling, voices)
select p.id, 'tts', '{MODEL_KEY}', 'Sarvam Bulbul v3',
  array[{", ".join(f"'{c}'" for c in LANGUAGES)}], false, false,
  '{json.dumps([{"id": s, "name": s.capitalize() + (" (default)" if i == 0 else "")} for i, s in enumerate(SPEAKERS)])}'::jsonb
from ai_providers p where p.key = 'sarvam'
on conflict (provider_id, kind, model_key) do nothing;
"""

DOWNGRADE = f"""
select set_config('app.platform_admin', 'on', true);
update ai_models set status = 'disabled', updated_at = now()
where model_key = '{MODEL_KEY}' and provider_id = (select id from ai_providers where key = 'sarvam');
"""


def upgrade() -> None:
    op.execute(SEED)


def downgrade() -> None:
    # Usage, routes and rate cards may reference the model, so it is disabled rather than deleted.
    op.execute(DOWNGRADE)
