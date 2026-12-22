"""受控恢复CLI拒绝错误参数时也不将调用方输入回显到日志。"""

import sys

import pytest

from agent_platform.bootstrap.database import new_id
from agent_platform.entrypoints.mfa_recovery import main


def test_invalid_recovery_cli_argument_does_not_echo_input(monkeypatch, capsys):
    """真实解析路径不进入数据库，类型错误中的合成秘密不能出现在stdout/stderr。"""
    sentinel = "synthetic-secret-argument-sentinel"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "mfa_recovery",
            "--account-id",
            new_id(),
            "--expected-revision",
            sentinel,
            "--reason",
            "隔离参数拒绝",
            "--operation-id",
            new_id(),
            "--output",
            "/tmp/never-created-mfa-recovery.json",
        ],
    )
    with pytest.raises(SystemExit) as stopped:
        main()
    assert stopped.value.code == 2
    output = capsys.readouterr()
    assert not output.out and sentinel not in output.err
