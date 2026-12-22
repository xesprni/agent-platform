"""精简 Linux 容器身份、旧主机摘要与缺少内核证据时的恢复边界。"""

import hashlib
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_platform.adapters.agent_runtime.process_proof import (
    LocalProcessProof,
    WorkerProcessIdentity,
)
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json

BOOT_ID = "d471a471-e060-4165-ae59-ef67bd0c7279"
NAMESPACE = "pid:[4026534112]"


@pytest.fixture
def kernel(monkeypatch):
    state = {"machine": "legacy", "boot": BOOT_ID, "namespace": NAMESPACE}
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr("socket.gethostname", lambda: "worker-a")
    stat = SimpleNamespace(st_ino=4026534112)
    read_text = Path.read_text

    def read_value(path, *args, **kwargs):
        if str(path) == "/etc/machine-id":
            value = state["machine"]
        elif str(path) == "/proc/sys/kernel/random/boot_id":
            value = state["boot"]
        else:
            return read_text(path, *args, **kwargs)
        if isinstance(value, Exception):
            raise value
        return value

    real_stat = Path.stat
    monkeypatch.setattr(
        Path,
        "stat",
        lambda path, *args, **kwargs: (
            stat if path == LocalProcessProof.PID_NAMESPACE else real_stat(path, *args, **kwargs)
        ),
    )
    monkeypatch.setattr(Path, "read_text", read_value)
    monkeypatch.setattr("os.readlink", lambda _: state["namespace"])
    return state, stat


def test_historical_machine_digest_is_preserved(kernel):
    expected = {
        "hostname": "worker-a",
        "machine": "legacy",
        "boot": BOOT_ID,
        "pid_namespace": NAMESPACE,
    }
    assert (
        LocalProcessProof.host_id() == hashlib.sha256(canonical_json(expected).encode()).hexdigest()
    )


@pytest.mark.parametrize("machine", [FileNotFoundError(), "", "  \n"])
def test_namespace_and_boot_isolate_workers_without_machine_id(kernel, machine):
    data, stat = kernel
    data["machine"] = machine
    original = LocalProcessProof.host_id()
    assert LocalProcessProof.host_id() == original
    data["boot"] = "bb42a3aa-d08b-43ec-bcd3-e3618ed8d4d4"
    assert LocalProcessProof.host_id() != original
    data["boot"] = BOOT_ID
    stat.st_ino += 1
    data["namespace"] = f"pid:[{stat.st_ino}]"
    with pytest.raises(DomainError) as error:
        LocalProcessProof().prove_dead(
            WorkerProcessIdentity(host=original, pid=1, process_started_at=datetime(2026, 1, 1))
        )
    assert error.value.code == "WORKER_HOST_MISMATCH"


@pytest.mark.parametrize(
    "key,value",
    [
        ("boot", ""),
        ("boot", "unknown"),
        ("boot", "c3c4ea4c-22fa-11ef-b995-0242ac120002"),
        ("namespace", "native"),
        ("namespace", "pid:[1]"),
        ("machine", PermissionError()),
    ],
)
def test_missing_or_unverifiable_kernel_evidence_is_rejected(kernel, key, value):
    data, _ = kernel
    data["machine"] = ""
    data[key] = value
    with pytest.raises(DomainError) as error:
        LocalProcessProof.host_id()
    assert error.value.code == "WORKER_PROOF_UNAVAILABLE"


def test_pid_namespace_read_denied_keeps_recovery_closed(kernel, monkeypatch):
    data, _ = kernel
    data["machine"] = ""

    def denied(_):
        raise PermissionError()

    monkeypatch.setattr("os.readlink", denied)
    with pytest.raises(DomainError) as error:
        LocalProcessProof.host_id()
    assert error.value.code == "WORKER_PROOF_UNAVAILABLE"
