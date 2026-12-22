"""已有库显式安装内置技能：python -m agent_platform.entrypoints.install_builtin_skills。

仅使用部署配置选定的已存在管理员，不创建账号、结构或 SDK 表；重复执行保留
已修改、停用和软删的 Skill。标准输出只有状态摘要，不打印 DSN 或底层异常。
"""

import asyncio
import json

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database
from agent_platform.modules.agents.builtin_skills import BuiltinSkillInstaller
from agent_platform.modules.policies.schemas import JsonObject
from agent_platform.shared.contracts import DomainError


async def install() -> JsonObject:
    """按进程生命周期释放数据库池，安装仅写入普通资产及同事务审计。"""
    settings = Settings()
    database = Database(settings)
    try:
        return (await BuiltinSkillInstaller(database, settings).install()).to_json()
    finally:
        await database.close()


def main() -> None:
    """输出可核对的资产标识和版本；失败退出码为 1，不输出凭据或数据库消息。"""
    try:
        print(json.dumps(asyncio.run(install()), ensure_ascii=False))
    except DomainError as error:
        print(json.dumps({"error": {"code": error.code, "message": error.message}}, ensure_ascii=False))
        raise SystemExit(1) from None
    except Exception:
        print(json.dumps({"error": {"code": "BUILTIN_SKILL_INSTALL_FAILED", "message": "安装失败，请核对部署配置和数据库状态"}}, ensure_ascii=False))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
