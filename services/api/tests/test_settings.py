from datetime import timedelta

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


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        pytest.param("PTP_RETENTION_RAW", "P3D", id="raw-within-1m-refresh-window"),
        pytest.param("PTP_RETENTION_1M", "P7D", id="1m-within-1h-refresh-window"),
    ],
)
def test_settings_reject_retention_a_rollup_refresh_would_reach_past(
    monkeypatch: pytest.MonkeyPatch, variable: str, value: str
) -> None:
    monkeypatch.setenv(variable, value)

    with pytest.raises(ValueError, match="refresh window"):
        Settings()


def test_retention_is_read_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PTP_RETENTION_RAW", "P14D")
    monkeypatch.setenv("PTP_RETENTION_1M", "P180D")
    monkeypatch.setenv("PTP_RETENTION_1H", "P730D")

    settings = Settings()

    assert (settings.retention_raw, settings.retention_1m, settings.retention_1h) == (
        timedelta(days=14),
        timedelta(days=180),
        timedelta(days=730),
    )
