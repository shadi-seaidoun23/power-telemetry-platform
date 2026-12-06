"""Edge programs configure the sender from the environment (CLI flags override per program)."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx2
import pytest

from ptp_contracts import Sample
from ptp_sender import SenderConfig, build_sender

T0 = datetime(2026, 12, 1, 10, tzinfo=UTC)


def samples(n: int) -> list[Sample]:
    return [
        Sample(time=T0 + timedelta(seconds=i), metric="cpu.temp_c", value=40.0) for i in range(n)
    ]


def test_settings_come_from_ptp_environment_variables(tmp_path: Path) -> None:
    config = SenderConfig.from_env(
        {
            "PTP_BATCH_MAX_SAMPLES": "8",
            "PTP_BATCH_INTERVAL_S": "2.5",
            "PTP_SPOOL_DIR": str(tmp_path),
            "PTP_SPOOL_MAX_BYTES": "1048576",
            "PTP_RETRY_BASE_DELAY_S": "0.5",
            "PTP_RETRY_MAX_DELAY_S": "30",
        }
    )

    assert config == SenderConfig(
        batch_max_samples=8,
        batch_interval_s=2.5,
        spool_dir=tmp_path,
        spool_max_bytes=1_048_576,
        retry_base_delay_s=0.5,
        retry_max_delay_s=30.0,
    )


def test_defaults_are_500_samples_5_seconds_and_a_64_mib_spool() -> None:
    config = SenderConfig.from_env({})

    assert (config.batch_max_samples, config.batch_interval_s) == (500, 5.0)
    assert config.spool_max_bytes == 64 * 1024 * 1024
    assert (config.retry_base_delay_s, config.retry_max_delay_s) == (1.0, 60.0)


@pytest.mark.parametrize("bad", [{"PTP_BATCH_MAX_SAMPLES": "0"}, {"PTP_SPOOL_MAX_BYTES": "-1"}])
def test_nonsense_values_are_refused(bad: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        SenderConfig.from_env(bad)


def test_the_built_sender_batches_at_the_configured_size(tmp_path: Path) -> None:
    posted: list[int] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        posted.append(len(body["samples"]))
        return httpx2.Response(
            200,
            json={
                "batch_id": body["batch_id"],
                "accepted": len(body["samples"]),
                "duplicate": False,
                "committed_at": T0.isoformat(),
            },
        )

    http = httpx2.Client(base_url="http://api", transport=httpx2.MockTransport(handle))
    config = SenderConfig(batch_max_samples=8, spool_dir=tmp_path)
    batching, reliable = build_sender(config, http, token="t")

    batching.add(samples(20))
    batching.flush()

    assert posted == [8, 8, 4]
    assert reliable.spool_depth == 0


def test_without_a_spool_dir_each_node_token_gets_its_own_spool(tmp_path: Path) -> None:
    config = SenderConfig(spool_root=tmp_path)

    assert config.spool_dir_for("token-a") != config.spool_dir_for("token-b")
    assert config.spool_dir_for("token-a") == config.spool_dir_for("token-a")
    assert config.spool_dir_for("token-a").parent == tmp_path
    assert "token-a" not in str(config.spool_dir_for("token-a"))
