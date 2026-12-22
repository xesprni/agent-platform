"""实际 DeepAgents 文件工具验证固定 Skill 只读与会话工作区边界。

仅替换模型推理，图、中间件和 MySQL checkpoint 均为真实实现；不访问宿主文件。
"""

import os

import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from runtime_fixtures import extension_by_uid
from sqlalchemy import update
from sqlalchemy.engine import make_url
from test_agent_worker import ScriptedModel

from agent_platform.adapters.agent_runtime.factory import AgentFactory
from agent_platform.bootstrap.config import Settings
from agent_platform.modules.agents.assets import AgentAssetService
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import (
    CreateAgentCommand,
    CreateSkillCommand,
    CreateThreadCommand,
    ModelCapabilities,
    ModelConnectionCommand,
    ModelCredential,
    SendMessageCommand,
    SkillBinding,
    UpdateSkillCommand,
)
from agent_platform.modules.agents.skill_package import SkillTextFile
from agent_platform.modules.agents.worker import AgentWorker
from agent_platform.modules.identity.models import Identity

pytestmark = pytest.mark.integration
pytest_plugins = ("test_agent_worker",)


@pytest.fixture(autouse=True)
def local_target_before_fixtures() -> None:
    """任何 fixture 写入前拒绝非本机隔离 MySQL。"""
    url = make_url(Settings().database_url)
    assert url.host == "127.0.0.1" and url.port == int(os.environ.get("AGENT_PLATFORM_TEST_MYSQL_PORT", "13306"))


class SkillFileModel(ScriptedModel):
    """先消费真实 Skill 回执，再写入工作区，最后尝试一个应被拒绝的路径。"""

    skill_path: str
    forbidden_operation: str

    def _reply(self, messages: list[BaseMessage]) -> ChatResult:
        receipts = [item for item in messages if isinstance(item, ToolMessage)]
        if not receipts:
            name, arguments = "read_file", {"file_path": self.skill_path}
        elif len(receipts) == 1:
            assert "固定技能第一版" in str(receipts[-1].content)
            assert "新技能第二版" not in str(receipts[-1].content)
            name, arguments = (
                "write_file",
                {
                    "file_path": "/workspace/evidence.md",
                    "content": "只读技能已读取，工作区允许记录合成证据。",
                },
            )
        elif len(receipts) == 2:
            assert receipts[-1].status != "error", receipts[-1]
            name = self.forbidden_operation
            if name == "edit_file":
                arguments = {
                    "file_path": self.skill_path,
                    "old_string": "固定技能第一版",
                    "new_string": "非法修改",
                }
            elif name == "read_file":
                arguments = {"file_path": "/workspace/../skills/secret.md"}
            else:
                arguments = {"file_path": self.skill_path, "content": "非法覆盖"}
        else:
            if self.forbidden_operation == "read_file":
                assert receipts[-1].status == "error" and "AGENT_FILE_DENIED" in str(receipts[-1].content)
                return ChatResult(generations=[ChatGeneration(message=AIMessage(content="路径被拒绝，未读取越界文件"))])
            raise AssertionError("被禁止的文件操作不应返回可继续执行的正常回执")
        return ChatResult(
            generations=[
                ChatGeneration(
                    message=AIMessage(
                        content="",
                        tool_calls=[
                            {"name": name, "args": arguments, "id": f"file-{len(receipts)}"}
                        ],
                        usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
                    )
                )
            ]
        )


@pytest.mark.parametrize("relative_path", ["SKILL.md", "refs/fields.md", "scripts/summary.py"])
@pytest.mark.parametrize("forbidden_operation", ["write_file", "edit_file", "read_file"])
async def test_skill_snapshot_readonly_and_workspace_are_enforced(
    environment, forbidden_operation, monkeypatch, relative_path
):
    """拒绝覆盖/编辑并停止；目录穿越反馈模型，所有路径仍保留原 Skill 与工作区。"""
    database, settings, runtime, persistence, actor = environment
    graphs = []
    original_create = AgentFactory.create

    def capture_graph(factory, build):
        """只保存真实图引用，稍后通过 SDK 重建 DeltaChannel，不直接读裸 checkpoint。"""
        graph = original_create(factory, build)
        graphs.append(graph)
        return graph

    monkeypatch.setattr(AgentFactory, "create", capture_graph)
    try:
        async with database.sessions() as session:
            assets = AgentAssetService(session, settings)
            model = await assets.create_model(
                ModelConnectionCommand(
                    capabilities=ModelCapabilities(streaming=True, structured_output=True, temperature=True, top_p=True),
                    name="文件工具合成模型",
                    base_url="https://model.invalid/v1",
                    model_ids=["fake"],
                    credential=ModelCredential(api_key="unused-synthetic-key"),
                ),
                actor,
            )
            skill = await assets.create_skill(
                CreateSkillCommand(
                    name="固定技能",
                    content="固定技能第一版：所有分析必须引用证据。",
                    files=[SkillTextFile(path="refs/fields.md", content="固定技能第一版：字段含义。"), SkillTextFile(path="scripts/summary.py", content="# 固定技能第一版\ndef summarize(rows):\n    return len(rows)\n")],
                ),
                actor,
            )
            config = CreateAgentCommand(name="文件边界").config
            config.model.connection_id = str(model["id"])
            config.model.model_id = "fake"
            config.skills = [SkillBinding(skill_id=str(skill["id"]), revision=1)]
            config.execution.max_tokens = 200000
            profiles = AgentProfileService(session, settings)
            profile = await profiles.create(
                CreateAgentCommand(name="只读Skill验收", config=config), actor
            )
            await profiles.publish(str(profile["id"]), 1, actor)
            await assets.update_skill(
                str(skill["id"]),
                UpdateSkillCommand(
                    expected_revision=1,
                    content="新技能第二版：不得偷偷替换旧发布依赖。",
                    files=[SkillTextFile(path="refs/fields.md", content="新技能第二版"), SkillTextFile(path="scripts/summary.py", content="# 新技能第二版")],
                ),
                actor,
            )
        conversations = ConversationService(database, settings)
        thread = await conversations.create(
            CreateThreadCommand(profile_id=str(profile["id"])), actor
        )
        accepted = await conversations.send(
            str(thread["id"]),
            SendMessageCommand(
                content="验证固定技能及文件路径边界。",
                idempotency_key="skill-files",
            ),
            actor,
        )
        root = f"/skills/{skill['id']}/skill-{skill['id']}/"
        path = root + relative_path
        await AgentWorker(
            database,
            settings,
            runtime,
            persistence,
            model_override=SkillFileModel(
                skill_path=path,
                forbidden_operation=forbidden_operation,
            ),
        ).execute(str(accepted["id"]))
        result = await conversations.get_run(str(accepted["id"]), actor)
        if forbidden_operation == "read_file":
            assert result["status"] == "SUCCEEDED" and result["result"]["content"] == "路径被拒绝，未读取越界文件", result
        else:
            assert result["status"] == "FAILED" and result["error"]["code"] == "AGENT_FILE_DENIED", result
        assert result["writer_stopped"] is True
        async with database.sessions() as session:
            extension = await extension_by_uid(session, accepted["id"])
            # 工具预算在路径校验前预留：两次成功调用及第三次拒绝尝试均计数，
            # 拒绝不意味着该调用未发生；后续仍验证固定 Skill 和合法工作区未被破坏。
            assert (
                extension is not None and extension.model_calls == (4 if forbidden_operation == "read_file" else 3)
                and extension.tool_calls == 3
            )
            checkpoint_id = extension.checkpoint_id
        assert persistence.checkpointer is not None and checkpoint_id
        checkpoint = await graphs[0].aget_state({"configurable": {"thread_id": checkpoint_id}})
        files = checkpoint.values["files"]
        original = files[path]["content"]
        assert isinstance(original, str)
        assert (
            "固定技能第一版" in original
            and "非法" not in original
            and "新技能第二版" not in original
        )
        assert "合成证据" in files["/workspace/evidence.md"]["content"]
        assert set(files) == {root + "SKILL.md", root + "refs/fields.md", root + "scripts/summary.py", "/workspace/evidence.md"}
    finally:
        async with database.sessions.begin() as session:
            await session.execute(
                update(Identity)
                .where(
                    Identity.id == actor.internal_id,
                    Identity.tenant_id == actor.tenant_id,
                )
                .values(enabled=False)
            )
