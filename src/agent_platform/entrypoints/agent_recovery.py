"""本机运维 CLI；python -m agent_platform.entrypoints.agent_recovery --help。"""
import argparse
import asyncio
import getpass
import json
from pathlib import Path

from pydantic import ValidationError

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.modules.agents.recovery import AgentRecoveryService, RecoverAgentCommand
from agent_platform.modules.identity.service import IdentityService
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.observability.contracts import ProcessRole


def parser() -> argparse.ArgumentParser:
    """token 只能从受保护文件或隐藏输入读取，不能作为命令行明文参数。"""
    result = argparse.ArgumentParser(description="同机确认旧 Agent 进程死亡后恢复或终止；不接受超时作为死亡证明。")
    result.add_argument("--run-id", required=True)
    result.add_argument("--expected-attempt", required=True, type=int)
    result.add_argument("--action", required=True, choices=["resume", "terminate"])
    result.add_argument("--reason", required=True, help="至少五个字符的运维原因，写入审计")
    result.add_argument("--token-file", type=Path, help="当前有效人工登录 token 文件；省略则隐藏输入")
    return result


async def execute(arguments: argparse.Namespace, token: str) -> dict[str, object]:
    """身份通过正常认证服务读取；恢复服务再次实时校验人工运维权限。"""
    settings = Settings()
    database = Database(settings)
    runtime = Runtime(database, settings, role=ProcessRole.CONTROL)
    runtime.start_metrics()
    try:
        async with database.sessions() as session:
            actor = await IdentityService(session, settings).authenticate(token)
        output = await AgentRecoveryService(database, settings, metrics=runtime.metrics).recover(RecoverAgentCommand(
            run_id=arguments.run_id, expected_attempt=arguments.expected_attempt,
            action=arguments.action, reason=arguments.reason), actor)
        return dict(output)
    finally:
        await runtime.close()
        await database.close()


def main() -> None:
    """只输出恢复元信息和稳定错误，不输出凭据、原会话输入或模型结果。"""
    arguments = parser().parse_args()
    try:
        token = arguments.token_file.read_text().strip() if arguments.token_file else getpass.getpass("人工运维登录 token：").strip()
        print(json.dumps(asyncio.run(execute(arguments, token)), ensure_ascii=False))
    except DomainError as error:
        print(json.dumps({"error": {"code": error.code, "message": error.message}}, ensure_ascii=False))
        raise SystemExit(1) from None
    except (OSError, ValidationError):
        print(json.dumps({"error": {"code": "RECOVERY_INPUT_INVALID", "message": "请检查 token 文件和恢复参数"}}, ensure_ascii=False))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
