"""Settings saved from the app, and the request guard that protects them."""

import os
import stat

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from deadlock_helper import coach, config


@pytest.fixture
def settings_dir(tmp_path, monkeypatch):
    for env in config.SETTINGS_ENV.values():
        monkeypatch.delenv(env, raising=False)
    config.use_settings(tmp_path)
    yield tmp_path
    config.use_settings(config.Paths.default().root)


def test_saved_setting_wins_over_env(settings_dir, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-env")
    assert config.anthropic_api_key() == "from-env" and config.setting_source("anthropic_api_key") == "env"
    config.save_settings({"anthropic_api_key": "from-page"})
    assert config.anthropic_api_key() == "from-page" and config.setting_source("anthropic_api_key") == "settings"
    f = settings_dir / config.SETTINGS_FILE
    assert stat.S_IMODE(os.stat(f).st_mode) == 0o600  # a key file only its owner can read
    config.save_settings({"anthropic_api_key": ""})  # removing it falls back to .env
    assert config.anthropic_api_key() == "from-env"


def test_numbers_and_unknown_settings(settings_dir):
    assert config.cache_limit_mb() == config.DEFAULT_CACHE_MB and config.my_account_id() is None
    config.save_settings({"cache_mb": "1200", "account_id": "1234"})
    assert config.cache_limit_bytes() == 1_200_000_000 and config.my_account_id() == 1234
    with pytest.raises(KeyError):
        config.save_settings({"something": "x"})


def test_chosen_model(settings_dir):
    assert coach.model() == coach.MODEL
    config.save_settings({"coach_model": "claude-haiku-5-5"})
    assert coach.model() == "claude-haiku-5-5"
    assert coach._request("claude-haiku-5-5") == {}  # no server-side fallback for Haiku
    assert coach._request("claude-sonnet-5-5")["fallbacks"] == "default"
    config.save_settings({"coach_model": "not-a-model"})
    assert coach.model() == coach.MODEL


def test_check_key_without_a_key(settings_dir):
    with pytest.raises(coach.CoachError):
        coach.check_key()


def _app(local_only):
    from deadlock_helper.server import install_guard

    app = FastAPI()
    install_guard(app, local_only)
    app.post("/x")(lambda: {"ok": True})
    app.get("/x")(lambda: {"ok": True})
    return app


def test_guard_refuses_cross_site_posts():
    c = TestClient(_app(False))
    assert c.post("/x").status_code == 200
    assert c.post("/x", headers={"Origin": "http://testserver"}).status_code == 200
    assert c.post("/x", headers={"Origin": "https://evil.example"}).status_code == 403
    assert c.get("/x", headers={"Origin": "https://evil.example"}).status_code == 200


def test_guard_refuses_other_host_names_on_loopback():
    c = TestClient(_app(True), base_url="http://127.0.0.1:8765")
    assert c.get("/x").status_code == 200
    assert c.get("/x", headers={"Host": "localhost:8765"}).status_code == 200
    assert c.get("/x", headers={"Host": "[::1]:8765"}).status_code == 200
    assert c.get("/x", headers={"Host": "rebind.evil.example:8765"}).status_code == 403
