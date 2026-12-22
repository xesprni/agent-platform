"""本机当前特征契约维护CLI；默认只读plan，apply须冻结清单和备份恢复证明。

示例：python -m agent_platform.entrypoints.policy_contract_maintenance plan
--change-id <精确ID> --manifest-file <0600清单路径> --token-file <人工令牌文件>。
输出仅含数量/摘要，正文备份与令牌不写普通日志。
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy.engine import make_url

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.entrypoints.legacy_agent_cleanup import (
    RestoreEvidence,
    file_digest,
    protected_read,
    protected_write,
)
from agent_platform.modules.identity.service import IdentityService
from agent_platform.modules.policies.contract_maintenance import (
    ContractMaintenanceManifest,
    ContractMaintenanceScope,
    PolicyContractMaintenanceService,
)
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import digest


def parser() -> argparse.ArgumentParser:
    """只接受精确ID，不提供全租户转换、删除或自动发布开关。"""
    result = argparse.ArgumentParser(description="未上线本机策略的当前契约维护，不删除历史事实")
    result.add_argument("action", choices=["plan", "apply"])
    result.add_argument("--change-id", action="append", default=[])
    result.add_argument("--deactivate-policy-id", action="append", default=[])
    result.add_argument("--reason", default="未上线项目仅保留当前特征契约，旧事实原样归档")
    result.add_argument("--manifest-file", type=Path, required=True)
    result.add_argument("--manifest-sha256")
    result.add_argument("--backup-file", type=Path)
    result.add_argument("--backup-sha256")
    result.add_argument("--restore-evidence-file", type=Path)
    result.add_argument("--maintenance-confirmed", action="store_true")
    result.add_argument("--result-file", type=Path)
    result.add_argument("--token-file", type=Path)
    return result


async def execute(arguments: argparse.Namespace, token: str) -> JsonObject:
    """先校验本机环境、人工身份和受保护证据，再调用无外部I/O的ORM用例。"""
    settings = Settings()
    url = make_url(settings.database_url)
    if url.host not in {"127.0.0.1", "localhost", "::1"}:
        raise DomainError("MAINTENANCE_LOCAL_ONLY", "仅允许本机数据库维护", 403)
    environment = digest({"driver": url.drivername, "host": url.host, "port": url.port,
        "database": url.database, "username": url.username})
    database = Database(settings)
    try:
        async with database.sessions() as session:
            actor = await IdentityService(session, settings).authenticate(token)
        service = PolicyContractMaintenanceService(database, settings, environment)
        if arguments.action == "plan":
            manifest = await service.plan(ContractMaintenanceScope(change_ids=arguments.change_id,
                deactivate_policy_ids=arguments.deactivate_policy_id, reason=arguments.reason), actor)
            value = manifest.model_dump(mode="json")
            protected_write(arguments.manifest_file, value)
            return {"maintenance_id": manifest.maintenance_id, "manifest_sha256": digest(value),
                "converted": sum(target.action == "convert" for target in manifest.changes),
                "archived": sum(target.action == "archive" for target in manifest.changes),
                "deactivated": len(manifest.policies)}
        if not arguments.maintenance_confirmed or not all((arguments.manifest_sha256,
                arguments.backup_file, arguments.backup_sha256, arguments.restore_evidence_file)):
            raise DomainError("MAINTENANCE_EVIDENCE_REQUIRED", "apply需要清单、备份摘要、隔离恢复证据及停写确认", 400)
        manifest = ContractMaintenanceManifest.model_validate_json(protected_read(arguments.manifest_file, 32 * 1024 * 1024))
        if digest(manifest.model_dump(mode="json")) != arguments.manifest_sha256:
            raise DomainError("MAINTENANCE_MANIFEST_DIGEST", "维护清单摘要不匹配", 409)
        restore = RestoreEvidence.model_validate_json(protected_read(arguments.restore_evidence_file))
        if (restore.backup_sha256 != arguments.backup_sha256
                or file_digest(arguments.backup_file) != arguments.backup_sha256):
            raise DomainError("MAINTENANCE_BACKUP_DIGEST", "备份与恢复证据摘要不一致", 409)
        receipt = await service.apply(manifest, actor)
        if arguments.result_file:
            protected_write(arguments.result_file, receipt)
        return receipt
    finally:
        await database.close()


def main() -> None:
    """不打印DSN、令牌、原始策略或底层异常文本。"""
    arguments = parser().parse_args()
    try:
        token = protected_read(arguments.token_file, 16384).strip() if arguments.token_file else getpass.getpass("人工维护token：").strip()
        print(json.dumps(asyncio.run(execute(arguments, token)), ensure_ascii=False))
    except DomainError as error:
        print(json.dumps({"error": {"code": error.code, "message": error.message}}, ensure_ascii=False))
        raise SystemExit(1) from None
    except (OSError, ValidationError):
        print(json.dumps({"error": {"code": "MAINTENANCE_INPUT_INVALID", "message": "请检查受控文件和精确输入"}}, ensure_ascii=False))
        raise SystemExit(1) from None
    except Exception as error:
        print(json.dumps({"error": {"code": "MAINTENANCE_INTERRUPTED", "exception_type": type(error).__name__}}, ensure_ascii=False))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
