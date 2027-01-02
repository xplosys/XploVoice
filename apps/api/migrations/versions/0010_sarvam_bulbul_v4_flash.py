# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Sarvam AI Bulbul V4 Flash text-to-speech model (M03 catalog).

Adds `bulbul:v4-flash` under the existing Sarvam provider with a starter set of voices, so it can be chosen on
AI providers, in tenant routes and in the agent builder. Details are from Sarvam's docs
(https://docs.sarvam.ai/api-reference/text-to-speech/convert and .../text-to-speech/voices): the model id, the
11 accepted language codes (plus Hinglish, sent as hi-IN), and voice (persona) ids of the form <name>_<language>_<style>. Malayalam and Odia
are accepted by the API but have no dedicated v4 personas; any persona is used for them. Sarvam lists over 200
personas; a platform admin can add more under Admin > AI catalog.

Like the other commercial models, no price is seeded: a platform admin enters the rate card (per character) from
Sarvam's current price list. Until then usage is recorded as unpriced. Managed use also needs the Sarvam key in
XV_PROVIDER_KEYS ({"sarvam": "..."}) and "managed available" turned on for Sarvam; customers can instead add
their own Sarvam key.

Revision ID: 0010_sarvam_bulbul_v4_flash
Revises: 0009_operations
"""

import json

from alembic import op

revision = "0010_sarvam_bulbul_v4_flash"
down_revision = "0009_operations"
branch_labels = None
depends_on = None

MODEL_KEY = "bulbul:v4-flash"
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

# (id, display name). The first entry is Sarvam's documented default persona for v4 Flash.
VOICES = [
    ("shubh_enhi_ads", "Shubh, Hindi-English, ads (default)"),
    ("shubh_enhi_banking", "Shubh, Hindi-English, banking"),
    ("shubh_enhi_companion", "Shubh, Hindi-English, companion"),
    ("ishita_enhi_companion", "Ishita, Hindi-English, companion"),
    ("shalini_enhi_companion", "Shalini, Hindi-English, companion"),
    ("simran_enhi_customer", "Simran, Hindi-English, customer care"),
    ("aparna_hi_customer", "Aparna, Hindi, customer care"),
    ("ritu_hi_customer", "Ritu, Hindi, customer care"),
    ("shubh_hi_ecomm", "Shubh, Hindi, e-commerce"),
    ("amit_hi_conversational", "Amit, Hindi, conversational"),
    ("aayan_hi_conversational", "Aayan, Hindi, conversational"),
    ("roopa_hi_companion", "Roopa, Hindi, companion"),
    ("ashok_hi_news", "Ashok, Hindi, news"),
    ("simran_en_customer", "Simran, English, customer care"),
    ("neha_en_customer", "Neha, English, customer care"),
    ("sanchita_en_companion", "Sanchita, English, companion"),
    ("aparna_en_edtech", "Aparna, English, education"),
    ("arnab_bn_conversation", "Arnab, Bengali, conversational"),
    ("roopa_bn_conversational", "Roopa, Bengali, conversational"),
    ("bhavik_gu_conversation", "Bhavik, Gujarati, conversational"),
    ("pooja_gu_customer", "Pooja, Gujarati, customer care"),
    ("chaitra_kn_conversation", "Chaitra, Kannada, conversational"),
    ("chetan_kn_conversation", "Chetan, Kannada, conversational"),
    ("ishita_mr_conversational", "Ishita, Marathi, conversational"),
    ("nilesh_mr_conversation", "Nilesh, Marathi, conversational"),
    ("anand_pa_customer", "Anand, Punjabi, customer care"),
    ("anand_pa_conversation", "Anand, Punjabi, conversational"),
    ("aravind_ta_ads", "Aravind, Tamil, ads"),
    ("vijay_ta_narration", "Vijay, Tamil, narration"),
    ("kavitha_te_conversation", "Kavitha, Telugu, conversational"),
    ("pooja_te_conversation", "Pooja, Telugu, conversational"),
]

# Kept as a constant so tests (which reset the catalog) can apply it.
SEED = f"""
select set_config('app.platform_admin', 'on', true);
insert into ai_models (provider_id, kind, model_key, display_name, languages, streaming, function_calling, voices)
select p.id, 'tts', '{MODEL_KEY}', 'Sarvam Bulbul V4 Flash',
  array[{", ".join(f"'{c}'" for c in LANGUAGES)}], false, false,
  '{json.dumps([{"id": i, "name": n} for i, n in VOICES])}'::jsonb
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
