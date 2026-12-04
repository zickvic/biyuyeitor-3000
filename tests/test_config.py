import pytest
from app.config import get_settings


def test_settings(monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("APP_TIMEZONE", "America/Mexico_City")
    monkeypatch.setenv("APP_CURRENCY", "MXN")
    settings = get_settings()
    assert settings.environment == "test"
    assert settings.timezone.key == "America/Mexico_City"
    assert settings.currency == "MXN"


def test_invalid_environment(monkeypatch):
    monkeypatch.setenv("APP_ENV", "invalid")
    with pytest.raises(ValueError):
        get_settings()


def test_invalid_currency(monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("APP_CURRENCY", "USD")
    with pytest.raises(ValueError):
        get_settings()
