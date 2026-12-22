"""本机维护文件与备份证明的无数据库校验。"""
import pytest

from agent_platform.entrypoints.legacy_agent_cleanup import (
    file_digest,
    protected_read,
    protected_write,
)
from agent_platform.shared.contracts import DomainError


def test_sensitive_files_are_atomic_and_owner_only(tmp_path):
    target = tmp_path / "manifest.json"
    protected_write(target, {"only": "synthetic"})
    assert target.stat().st_mode & 0o777 == 0o600
    assert protected_read(target) == '{"only":"synthetic"}\n'
    assert len(file_digest(target)) == 64
    target.chmod(0o644)
    with pytest.raises(DomainError):
        protected_read(target)
    with pytest.raises(DomainError):
        file_digest(target)
