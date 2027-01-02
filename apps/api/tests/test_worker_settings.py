# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
"""The voice worker reads its API key the way the API does: production mounts secrets as files under
XV_SECRETS_DIR and sets no environment variable, so a worker that only read the environment sent the development
key and every call failed with 401 at bootstrap."""

import pytest

from xplovoice_worker.main import DEV_WORKER_KEY, setting, worker_key


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv("XV_SECRETS_DIR", raising=False)
    monkeypatch.delenv("XV_WORKER_KEY", raising=False)


def test_the_secret_file_is_read_and_wins_over_the_environment(tmp_path, monkeypatch):
    (tmp_path / "XV_WORKER_KEY").write_text("k" * 64 + "\n")
    monkeypatch.setenv("XV_SECRETS_DIR", str(tmp_path))
    monkeypatch.setenv("XV_WORKER_KEY", "from-the-environment-0000")
    assert worker_key("production") == "k" * 64


def test_the_environment_is_used_without_a_secret_file(tmp_path, monkeypatch):
    monkeypatch.setenv("XV_SECRETS_DIR", str(tmp_path))  # mounted, but without this secret
    monkeypatch.setenv("XV_WORKER_KEY", "from-the-environment-0000")
    assert worker_key("production") == "from-the-environment-0000"


def test_an_empty_secret_file_falls_back_to_the_environment(tmp_path, monkeypatch):
    (tmp_path / "XV_WORKER_KEY").write_text("\n")
    monkeypatch.setenv("XV_SECRETS_DIR", str(tmp_path))
    assert setting("XV_WORKER_KEY", "fallback") == "fallback"


@pytest.mark.parametrize("environment", ["production", "staging"])
def test_a_missing_key_stops_the_worker_outside_development(environment):
    with pytest.raises(SystemExit, match="XV_WORKER_KEY is not set"):
        worker_key(environment)


def test_development_keeps_its_default_key():
    assert worker_key("development") == DEV_WORKER_KEY
