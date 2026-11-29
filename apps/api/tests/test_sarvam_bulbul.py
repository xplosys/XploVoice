# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""Sarvam Bulbul V4 Flash in the catalog (migration 0010): listed with its voices, routable as a TTS model with
the XploVoice-managed Sarvam key from settings, and metered in characters. MockTransport only; no real key."""

import base64
import importlib.util
import io
import json
import pathlib
import wave

import httpx
import pytest
from sqlalchemy import text

from xplovoice_api.core.config import get_settings
from xplovoice_api.modules.m03_ai.adapters import base

from .conftest import auth, register
from .test_ai import set_routes, usage

_spec = importlib.util.spec_from_file_location(
    "seed_0010", pathlib.Path(__file__).parents[1] / "migrations/versions/0010_sarvam_bulbul_v4_flash.py"
)
SEED = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(SEED)  # type: ignore[union-attr]
_spec3 = importlib.util.spec_from_file_location(
    "seed_0011", pathlib.Path(__file__).parents[1] / "migrations/versions/0011_sarvam_bulbul_v3.py"
)
SEED_V3 = importlib.util.module_from_spec(_spec3)
_spec3.loader.exec_module(SEED_V3)  # type: ignore[union-attr]


@pytest.fixture(autouse=True)
def bulbul(owner_engine):
    s = get_settings()
    saved = dict(s.provider_keys)
    with owner_engine.begin() as c:
        c.execute(text(SEED_V3.SEED))
        c.execute(text(SEED.SEED))  # conftest resets the catalog to the mock seed before each test
    yield
    s.provider_keys.clear()
    s.provider_keys.update(saved)
    base.set_transport(None)
    with owner_engine.begin() as c:
        c.execute(text("select set_config('app.platform_admin','on',true)"))
        c.execute(text("update ai_providers set managed_available = false where key = 'sarvam'"))


def _wav() -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * 1600)
    return buf.getvalue()


def _bulbul(client, tok) -> dict:
    cat = {p["key"]: p for p in client.get("/v1/ai/catalog", headers=auth(tok)).json()}
    return next(m for m in cat["sarvam"]["models"] if m["model_key"] == "bulbul:v4-flash")


def test_catalog_lists_bulbul_v4_flash_with_voices_and_no_invented_price(client):
    t = register(client)
    m = _bulbul(client, t)
    assert m["kind"] == "tts" and m["display_name"] == "Sarvam Bulbul V4 Flash"
    assert {"hi-IN", "hi-Latn-IN", "en-IN", "ta-IN", "od-IN"} <= set(m["languages"])
    ids = [v["id"] for v in m["voices"]]
    assert ids[0] == "shubh_enhi_ads" and len(ids) == len(set(ids)) and all("_" in i for i in ids)
    assert m["prices"] == []  # entered by a platform admin from Sarvam's price list


def test_bulbul_route_uses_managed_key_from_settings_and_meters_characters(client, owner_engine):
    t = register(client)
    m = _bulbul(client, t)
    # Without the managed key the model is skipped with a clear reason, never called.
    assert set_routes(client, t, "tts", [{"model_id": m["id"]}]).status_code == 200
    check = client.get("/v1/ai/routes/tts/check", params={"language": "hi-IN"}, headers=auth(t)).json()
    assert check["usable"] == [] and "awaiting configuration" in check["skipped"][0]["reason"]

    get_settings().provider_keys["sarvam"] = "sk-sarvam-managed"
    with owner_engine.begin() as c:
        c.execute(text("select set_config('app.platform_admin','on',true)"))
        c.execute(text("update ai_providers set managed_available = true where key = 'sarvam'"))
    seen = []

    def sarvam(request):
        seen.append(request)
        return httpx.Response(200, json={"request_id": "r", "audios": [base64.b64encode(_wav()).decode()]})

    base.set_transport(httpx.MockTransport(sarvam))
    say = "Aapka appointment kal 10 baje hai"
    r = client.post(
        "/v1/ai/test/speech",
        headers=auth(t),
        json={"text": say, "voice": "ritu_hi_customer", "language": "hi-IN"},
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["provider"] == "Sarvam AI" and out["account"] == "managed" and out["units"] == {"character": len(say)}
    req = seen[0]
    assert str(req.url) == "https://api.sarvam.ai/text-to-speech"
    assert req.headers["api-subscription-key"] == "sk-sarvam-managed"
    body = json.loads(req.content)
    assert body["model"] == "bulbul:v4-flash" and body["speaker"] == "ritu_hi_customer"
    rows = usage(owner_engine, t["tenant_id"])
    assert [(r.unit, float(r.quantity), r.priced) for r in rows] == [("character", len(say), False)]


def test_hinglish_agents_can_route_to_bulbul_but_unsupported_languages_are_skipped(client):
    t = register(client)
    m = _bulbul(client, t)
    assert set_routes(client, t, "tts", [{"model_id": m["id"]}]).status_code == 200
    for lang, ok in (("hi-Latn-IN", True), ("fr-FR", False)):
        check = client.get("/v1/ai/routes/tts/check", params={"language": lang}, headers=auth(t)).json()
        reasons = [s["reason"] for s in check["skipped"]]
        assert ok == (not any("does not support" in x for x in reasons)), (lang, reasons)


def test_catalog_lists_bulbul_v3_with_its_own_documented_speakers(client):
    t = register(client)
    cat = {p["key"]: p for p in client.get("/v1/ai/catalog", headers=auth(t)).json()}
    models = {m["model_key"]: m for m in cat["sarvam"]["models"]}
    assert set(models) >= {"bulbul:v3", "bulbul:v4-flash"}
    v3 = [v["id"] for v in models["bulbul:v3"]["voices"]]
    assert v3[0] == "shubh" and len(v3) == 37 and not any("_" in v for v in v3)  # never v4 personas
    assert models["bulbul:v3"]["prices"] == []
