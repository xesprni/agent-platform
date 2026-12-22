"""执行2.0专用入口的真实注册片段，区分成功空集、已存在和目录读取失败。"""

import os
import subprocess
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    "metadata,show_exit,expected_exit,writes",
    [
        ("", 0, 0, 1),
        ("BackendId\tHost\tHeartbeatPort\n", 0, 0, 1),
        ("BackendId\tHost\tHeartbeatPort\n1\t10.247.86.3\t9050\n", 0, 0, 0),
        ("unexpected\n", 0, 2, 0),
        ("", 1, 1, 0),
    ],
)
def test_registration_handles_empty_set_without_repeating_existing_node(
    metadata: str, show_exit: int, expected_exit: int, writes: int, tmp_path: Path
) -> None:
    source = (ROOT / "deploy/compose.compatibility.doris20.yml").read_text()
    start = source.index("        backends=")
    end = source.index("        exec bash /opt/apache-doris/be/bin/start_be.sh", start)
    script = textwrap.dedent(source[start:end]).replace("$$", "$")
    command = tmp_path / "mysql"
    command.write_text("""#!/bin/bash
for argument in "$@"; do
  if [[ "$argument" == 'SHOW BACKENDS' ]]; then
    printf '%s' "$TEST_BACKENDS"
    exit "$TEST_SHOW_EXIT"
  fi
  if [[ "$argument" == "ALTER SYSTEM ADD BACKEND "* ]]; then
    printf '%s\\n' "$argument" >> "$TEST_WRITES"
    exit 0
  fi
done
exit 42
""")
    command.chmod(0o700)
    log = tmp_path / "writes"
    completed = subprocess.run(
        ["bash", "-ec", script],
        env={
            **os.environ,
            "PATH": str(tmp_path) + os.pathsep + os.environ.get("PATH", ""),
            "AGENT_PLATFORM_FE_IP": "10.247.86.2",
            "BE_ADDR": "10.247.86.3:9050",
            "TEST_BACKENDS": metadata,
            "TEST_SHOW_EXIT": str(show_exit),
            "TEST_WRITES": str(log),
        },
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert completed.returncode == expected_exit, completed.stderr
    actual_writes = log.read_text().splitlines() if log.exists() else []
    assert len(actual_writes) == writes
    if writes:
        assert actual_writes == ["ALTER SYSTEM ADD BACKEND '10.247.86.3:9050'"]
