import pytest

from ptp_api.settings import Settings


def test_settings_are_read_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PTP_DATABASE_URL", "postgresql://u:p@db.example:5433/telemetry")
    monkeypatch.setenv("PTP_LOG_LEVEL", "DEBUG")

    settings = Settings()

    assert settings.database_url == "postgresql://u:p@db.example:5433/telemetry"
    assert settings.log_level == "DEBUG"


def test_settings_reject_an_unknown_log_level(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PTP_LOG_LEVEL", "LOUD")

    with pytest.raises(ValueError):
        Settings()
