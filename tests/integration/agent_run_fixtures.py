"""通过正式服务构造可执行 Agent 父运行，供核心工具和状态机集成测试复用。

只登记模型协议资产，不发起模型网络请求；Profile 发布、会话和固定运行关联均由
真实 ORM 应用服务创建。调用者可在此基础上测试工具权限，不能以孤立通用 Run
替代执行归属，也不会重置已有身份的权限。
"""

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    AgentBasicOptions,
    AgentConfig,
    CreateAgentCommand,
    CreateThreadCommand,
    ModelCapabilities,
    ModelConnectionCommand,
    ModelCredential,
    RequestModelSelection,
    SendMessageCommand,
)
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.identity.schemas import Actor
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.service import RunService


async def accepted_agent_run(
    core: tuple[Database, Settings, Actor],
    config: AgentConfig | None = None,
    *,
    scenario: str,
) -> Run:
    """创建独立已发布配置及排队运行；保留传入工具/资源配置且不修改原对象。

    core 提供本项测试的数据库、设置和可信身份，scenario 保留测试业务分类。
    调用者必须先通过真实身份服务或 persisted_actor 建立身份；不覆盖已有撤权事实。
    返回具有真实 Profile/Thread/AgentRun 关联的 Run；模型网络始终未调用。
    """
    database, settings, actor = core
    async with database.sessions() as session:
        identity = await session.get(Identity, actor.internal_id)
        if identity is None or identity.uid != actor.id or identity.tenant_id != actor.tenant_id:
            raise AssertionError("核心fixture必须先建立真实的可信身份")
    async with database.sessions() as session:
        model = await AgentAssetService(session, settings).create_model(
            ModelConnectionCommand(
                capabilities=ModelCapabilities(
                    streaming=True, structured_output=False, temperature=False, top_p=False
                ),
                name="核心工具测试模型",
                base_url="https://model.invalid/v1",
                model_ids=["fake"],
                credential=ModelCredential(api_key="test-secret"),
            ),
            actor,
        )
        fixed = (config or AgentConfig()).model_copy(deep=True)
        fixed.model = RequestModelSelection(connection_id=str(model["id"]), model_id="fake")
        fixed.basic = AgentBasicOptions(scenario=scenario)
        profiles = AgentProfileService(session, settings)
        profile = await profiles.create(
            CreateAgentCommand(name="核心工具测试", config=fixed), actor
        )
        await profiles.publish(str(profile["id"]), 1, actor)
    conversations = ConversationService(database, settings)
    thread = await conversations.create(CreateThreadCommand(profile_id=str(profile["id"])), actor)
    accepted = await conversations.send(
        str(thread["id"]),
        SendMessageCommand(content="测试", idempotency_key=new_id()),
        actor,
    )
    return await RunService(database, settings).get(str(accepted["id"]), actor)
