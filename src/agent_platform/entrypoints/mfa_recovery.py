"""最后管理员遗失全部因子的受控部署恢复；秘密只写新建0600文件。"""

import argparse
import asyncio
import os
from pathlib import Path
from typing import Final, NoReturn

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.modules.identity.access_schemas import DeploymentMfaRecoveryCommand
from agent_platform.modules.identity.account_service import AccountService
from agent_platform.shared.contracts import DomainError


class RecoveryEnvironment:
    """密码仅允许由受控进程环境提供，不接收命令行秘密。"""

    PASSWORD: Final = "AGENT_PLATFORM_MFA_RECOVERY_PASSWORD"


class RecoveryArguments(argparse.ArgumentParser):
    """参数错误不回显原输入，避免误填密码时由argparse写入终端日志。"""

    def error(self, message: str) -> NoReturn:
        """输出固定错误；密码只能使用受控环境变量。"""
        self.exit(2, "命令行参数无效；密码仅允许通过受控环境变量提供。\n")


async def issue_to_file(command: DeploymentMfaRecoveryCommand, output: Path) -> None:
    """先保留新文件再提交恢复事实；提交或写文件未知时不得自动重新签发。

    输出目录须已受控创建，文件存在时在连接数据库前拒绝。失败保留空文件用于
    提示结果待核验；不会覆盖原文件或向stdout/异常中写入密码及恢复秘密。
    """
    descriptor = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        settings = Settings(_env_file=None)
        database = Database(settings)
        try:
            async with database.sessions() as session:
                result = await AccountService(session, settings).recover_mfa_from_deployment(
                    command
                )
            handle.write(result.model_dump_json())
            handle.flush()
            os.fsync(handle.fileno())
        finally:
            await database.close()


def main() -> None:
    """本机配置与当前密码通过环境注入，控制台只打印完成状态。"""
    parser = RecoveryArguments(description="受控签发管理员MFA恢复凭据，不输出秘密")
    parser.add_argument("--account-id", required=True)
    parser.add_argument("--expected-revision", type=int, required=True)
    parser.add_argument("--reason", required=True)
    parser.add_argument("--operation-id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        command = DeploymentMfaRecoveryCommand(
            account_id=args.account_id,
            expected_revision=args.expected_revision,
            reason=args.reason,
            operation_id=args.operation_id,
            password=os.environ.pop(RecoveryEnvironment.PASSWORD, ""),
        )
        asyncio.run(issue_to_file(command, args.output))
    except (DomainError, ValidationError, SQLAlchemyError, OSError, ValueError):
        raise SystemExit(
            "恢复未能确认完成；请核验账号修订和受控输出文件，不要盲目重复签发。"
        ) from None
    print("恢复凭据已写入新建受控文件；MFA尚未关闭，需本人密码完成恢复后正常重登。")


if __name__ == "__main__":
    main()
