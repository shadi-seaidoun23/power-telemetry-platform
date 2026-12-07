"""Fixtures: a fake sysfs tree per test and a clock the test moves."""

from pathlib import Path

import pytest

from ptp_collector.fake_sysfs import FakeClock, FakeSys


@pytest.fixture
def sysfs(tmp_path: Path) -> FakeSys:
    return FakeSys(tmp_path / "sys")


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()
