"""本机旧开发Agent维护CLI；令牌/清单/恢复证明来自0600文件，默认仅生成清单。"""
from __future__ import annotations

import argparse
import asyncio
import getpass
import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError
from sqlalchemy.engine import make_url

from agent_platform.adapters.agent_runtime.persistence import (
    AgentPersistenceFactory,
    PersistenceOptions,
)
from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.modules.agents.legacy_cleanup import (
    LegacyAgentCleanupService,
    LegacyCleanupEvidence,
    LegacyCleanupManifest,
    LegacyCleanupScope,
)
from agent_platform.modules.identity.service import IdentityService
from agent_platform.modules.policies.schemas import JsonObject, StrictModel
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json, digest


class RestoreEvidence(StrictModel):
    """受控恢复记录仅含摘要/隔离实例标识，实际演练由维护者完成并留档。"""

    backup_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    isolated_instance: str = Field(min_length=1, max_length=200)
    verified: Literal[True]
    isolated: Literal[True]


def protected_read(path: Path, maximum: int = 4 * 1024 * 1024) -> str:
    """拒绝组/其他用户可读写的输入和过大清单，不将敏感内容输出到终端。"""
    if stat.S_IMODE(path.stat().st_mode) & 0o077 or path.stat().st_size > maximum:
        raise DomainError("CLEANUP_FILE_PERMISSIONS", "维护文件需0600且不超过允许体积", 400)
    return path.read_text()


def protected_write(path: Path, value: object) -> None:
    """原子替换受控清单/结果；禁止把秘密作为普通artifact公开。"""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name(path.name + ".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w") as stream:
            stream.write(canonical_json(value) + "\n")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def file_digest(path: Path) -> str:
    """流式验证完整物理归档，不把大备份一次读入内存。"""
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise DomainError("CLEANUP_BACKUP_PERMISSIONS", "完整备份必须使用0600权限", 400)
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def parser() -> argparse.ArgumentParser:
    """apply需要清单/备份摘要、实际隔离恢复记录和本机停写确认。"""
    result = argparse.ArgumentParser(description="仅维护当前人工身份可见的精确旧开发Agent；不支持全库模式")
    result.add_argument("action", choices=["plan", "apply"])
    result.add_argument("--profile-id", action="append", default=[])
    result.add_argument("--reason", default="清理本机旧协议开发对象，已验证完整备份与恢复")
    result.add_argument("--manifest-file", type=Path, required=True)
    result.add_argument("--manifest-sha256")
    result.add_argument("--backup-file", type=Path)
    result.add_argument("--backup-sha256")
    result.add_argument("--restore-evidence-file", type=Path)
    result.add_argument("--maintenance-confirmed", action="store_true")
    result.add_argument("--result-file", type=Path)
    result.add_argument("--token-file", type=Path, help="有效人工登录token，省略则隐藏输入")
    return result


async def execute(arguments: argparse.Namespace, token: str) -> JsonObject:
    """不启动Runtime/派发器；整个生命周期只打开ORM与必要的锁版SDK池。"""
    settings = Settings()
    url = make_url(settings.database_url)
    if url.host not in {"127.0.0.1", "localhost", "::1"}:
        raise DomainError("CLEANUP_LOCAL_ONLY", "维护工具仅允许本机数据库", 403)
    source = digest({"driver": url.drivername, "host": url.host, "port": url.port,
                     "database": url.database, "username": url.username})
    database = Database(settings)
    persistence: AgentPersistenceFactory | None = None
    try:
        async with database.sessions() as session:
            actor = await IdentityService(session, settings).authenticate(token)
        if arguments.action == "plan":
            manifest = await LegacyAgentCleanupService(database, source).plan(
                LegacyCleanupScope(profile_ids=arguments.profile_id, reason=arguments.reason), actor)
            value = manifest.model_dump(mode="json")
            protected_write(arguments.manifest_file, value)
            return {"cleanup_id": manifest.cleanup_id, "manifest_sha256": digest(value),
                    "candidates": len(manifest.targets), "excluded": len(manifest.excluded)}
        if not arguments.maintenance_confirmed or not all((arguments.manifest_sha256,
                arguments.backup_file, arguments.backup_sha256, arguments.restore_evidence_file)):
            raise DomainError("CLEANUP_EVIDENCE_REQUIRED", "apply需要清单与完整备份摘要、隔离恢复记录和停写确认", 400)
        manifest = LegacyCleanupManifest.model_validate_json(protected_read(arguments.manifest_file))
        if digest(manifest.model_dump(mode="json")) != arguments.manifest_sha256:
            raise DomainError("CLEANUP_MANIFEST_DIGEST", "清单摘要不匹配", 409)
        restore = RestoreEvidence.model_validate_json(protected_read(arguments.restore_evidence_file))
        if (restore.backup_sha256 != arguments.backup_sha256
                or file_digest(arguments.backup_file) != arguments.backup_sha256):
            raise DomainError("CLEANUP_BACKUP_DIGEST", "恢复记录、备份及所声明摘要不一致", 409)
        if any(target.run_ids for target in manifest.targets):
            persistence = await AgentPersistenceFactory(PersistenceOptions(
                database_url=settings.database_url)).open()
        result = await LegacyAgentCleanupService(database, source, persistence).apply(manifest,
            LegacyCleanupEvidence(backup_sha256=arguments.backup_sha256,
                restore_verified=True, maintenance_confirmed=True), actor)
        if arguments.result_file:
            protected_write(arguments.result_file, result.model_dump(mode="json"))
        return {"cleanup_id": result.cleanup_id, "completed": len(result.completed),
                "excluded": len(manifest.excluded), "preserves_shared_resources_and_audit": True}
    finally:
        if persistence is not None:
            await persistence.close()
        await database.close()


def main() -> None:
    """终端只打印摘要和稳定错误，不泄露原文、密钥或模型输入。"""
    arguments = parser().parse_args()
    try:
        token = protected_read(arguments.token_file, 16384).strip() if arguments.token_file else getpass.getpass("人工维护token：").strip()
        print(json.dumps(asyncio.run(execute(arguments, token)), ensure_ascii=False))
    except DomainError as error:
        print(json.dumps({"error": {"code": error.code, "message": error.message}}, ensure_ascii=False))
        raise SystemExit(1) from None
    except (OSError, ValidationError):
        print(json.dumps({"error": {"code": "CLEANUP_INPUT_INVALID", "message": "请检查受控文件、输入和本机维护条件"}}, ensure_ascii=False))
        raise SystemExit(1) from None
    except Exception as error:
        # SDK可能已完成部分精确删除；保留清单/冻结事实，不能把异常当作全部回滚。
        print(json.dumps({"error": {"code": "CLEANUP_INTERRUPTED",
            "message": "维护未完成，请依据原清单和审计核验后重试", "exception_type": type(error).__name__}}, ensure_ascii=False))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
