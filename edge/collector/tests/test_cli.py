"""The Collector program's options, as an operator types them."""

from pathlib import Path

import pytest

from ptp_collector.__main__ import parse_args


def test_defaults_read_sys_and_name_the_node_after_the_host(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.delenv("PTP_SYS_ROOT", raising=False)
    monkeypatch.setattr("socket.gethostname", lambda: "Lab MacBook Pro.local")

    args = parse_args([])

    assert args.sys_root == Path("/sys")
    assert args.name == "Lab-MacBook-Pro.local"
    assert args.credentials_file == tmp_path / "ptp" / "nodes" / "Lab-MacBook-Pro.local.json"
    assert args.duration is None
    assert args.interval == 1.0


def test_the_sysfs_root_can_point_elsewhere(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PTP_SYS_ROOT", "/host/sys")

    assert parse_args([]).sys_root == Path("/host/sys")
    assert parse_args(["--sys-root", "/tmp/fake"]).sys_root == Path("/tmp/fake")


@pytest.mark.parametrize("argv", [["--interval", "0"], ["--name", "bad name!"]])
def test_bad_options_are_refused(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        parse_args(argv)
