"""真实 MySQL 验证当前会话精确读取仍受 Profile、租户和所有者范围限定。"""

import pytest
from test_agent_configuration import configured
from test_agent_configuration import environment as environment

from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.conversations import ConversationService
from agent_platform.modules.agents.schemas import CreateThreadCommand, ThreadListQuery

pytestmark = pytest.mark.integration


async def test_exact_thread_read_keeps_owner_tenant_and_profile_boundaries(environment):
    database, settings, actor = environment
    profile, _, _ = await configured(environment)
    service = ConversationService(database, settings)
    thread = await service.create(CreateThreadCommand(profile_id=profile["id"]), actor)
    await service.create(CreateThreadCommand(profile_id=profile["id"]), actor)
    query = ThreadListQuery(thread_id=thread["id"], profile_id=profile["id"], limit=1)
    response = await service.list(query, actor)
    assert response["total"] == 1
    assert [item["id"] for item in response["items"]] == [thread["id"]]
    assert (await service.list(query.model_copy(update={"profile_id": new_id()}), actor))["total"] == 0
    assert (await service.list(query.model_copy(update={"thread_id": new_id()}), actor))["items"] == []
    for changes in [{"id": new_id(), "internal_id": -1}, {"tenant_id": new_id()}]:
        other = actor.model_copy(update=changes)
        assert (await service.list(query, other))["items"] == []
