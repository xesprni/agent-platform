"""真实 MySQL 保存的历史名单草稿可以读取，但预检明确拒绝。"""
import json
from pathlib import Path

import pytest
from test_core import core as core

from agent_platform.bootstrap.database import new_id
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    CreatePolicyCommand,
    RevisionCommand,
)
from agent_platform.modules.changes.service import RuleService

pytestmark = pytest.mark.integration


@pytest.fixture
def retired_list_bundle():
    return json.loads(Path("tests/fixtures/list_policy_bundle.json").read_text())


async def test_stored_list_draft_cannot_be_checked_or_published(core, retired_list_bundle) -> None:
    database, settings, actor = core
    raw = retired_list_bundle
    async with database.sessions() as session:
        service = RuleService(session, settings)
        policy = await service.create_policy(CreatePolicyCommand(name="已下线名单草稿", scenario=new_id()), actor)
        change = await service.create(policy.uid, CreateChangeCommand(bundle=raw), actor)
        assert change.bundle["list_bindings"] == raw["list_bindings"]
        checked = await service.check(change.uid, RevisionCommand(expected_revision=change.revision), actor)
        assert checked.check_report["passed"] is False
        compile_check = next(item for item in checked.check_report["checks"] if item["name"] == "compile")
        assert compile_check["status"] == "FAILED"
        assert "名单功能已移除" in compile_check["message"]
