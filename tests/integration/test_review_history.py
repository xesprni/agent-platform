"""真实 MySQL 审核记录：过期批准保留但不匹配当前内容，跨租户不可枚举。"""

import pytest
from identity_fixtures import ActorFixtureOptions, persisted_actor

from agent_platform.bootstrap.config import Settings
from agent_platform.bootstrap.database import Database, new_id
from agent_platform.modules.changes.history import ReviewHistoryQuery, ReviewHistoryService
from agent_platform.modules.changes.schemas import (
    CreateChangeCommand,
    CreatePolicyCommand,
    RejectCommand,
    RevisionCommand,
    SaveChangeCommand,
)
from agent_platform.modules.changes.service import RuleService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


@pytest.fixture
async def history_case():
    """随机租户只创建合成策略；不修改已有业务记录。"""
    settings = Settings()
    database = Database(settings)
    actor = await persisted_actor(
        database, ActorFixtureOptions(tenant_id="review-history-" + new_id())
    )
    try:
        async with database.sessions() as session:
            rules = RuleService(session, settings)
            policy = await rules.create_policy(
                CreatePolicyCommand(name="审核历史测试", scenario=new_id()), actor
            )
            change = await rules.create(
                policy.uid,
                CreateChangeCommand(
                    bundle={
                        "schema_version": 2,
                        "graph": {
                            "nodes": [
                                {
                                    "id": "result",
                                    "kind": "output",
                                    "bindings": {"score": "request.score"},
                                }
                            ]
                        },
                    }
                ),
                actor,
            )
            await rules.check(change.uid, RevisionCommand(expected_revision=1), actor)
            await rules.submit_review(change.uid, RevisionCommand(expected_revision=1), actor)
            await rules.reject(
                change.uid, RejectCommand(expected_revision=1, reason="补充样本后重审"), actor
            )
            await rules.check(change.uid, RevisionCommand(expected_revision=2), actor)
            await rules.submit_review(change.uid, RevisionCommand(expected_revision=2), actor)
            await rules.approve(change.uid, RevisionCommand(expected_revision=2), actor)
            change_id = change.uid
        yield database, settings, actor, change_id
    finally:
        await database.close()


async def test_history_pagination_and_obsolete_approval(history_case) -> None:
    database, settings, actor, change_id = history_case
    async with database.sessions() as session:
        history = ReviewHistoryService(session)
        first = await history.list(ReviewHistoryQuery(change_id=change_id, limit=1), actor)
        assert first.total == 2 and len(first.items) == 1
        assert first.items[0].decision == "APPROVE"
        assert first.items[0].matches_current_content
        assert first.items[0].reviewer_id == actor.id
        assert first.items[0].reviewed_at.tzinfo is not None
        second = await history.list(
            ReviewHistoryQuery(change_id=change_id, offset=1, limit=1), actor
        )
        assert second.items[0].decision == "REJECT"
        assert second.items[0].reason == "补充样本后重审"
        assert not second.items[0].matches_current_content
    async with database.sessions() as session:
        rules = RuleService(session, settings)
        change = await rules.get(change_id, actor)
        await rules.save(
            change_id, SaveChangeCommand(expected_revision=2, bundle=change.bundle), actor
        )
    async with database.sessions() as session:
        current = await ReviewHistoryService(session).list(
            ReviewHistoryQuery(change_id=change_id), actor
        )
        assert current.current_revision == 3
        assert current.total == 2
        assert all(not item.matches_current_content for item in current.items)
        assert current.items[0].report_digest == first.items[0].report_digest


async def test_history_rejects_cross_tenant_and_missing_read(history_case) -> None:
    database, _, actor, change_id = history_case
    for denied, code in (
        (actor.model_copy(update={"tenant_id": new_id()}), "NOT_FOUND"),
        (actor.model_copy(update={"permissions": frozenset()}), "FORBIDDEN"),
    ):
        async with database.sessions() as session:
            with pytest.raises(DomainError) as error:
                await ReviewHistoryService(session).list(
                    ReviewHistoryQuery(change_id=change_id), denied
                )
            assert error.value.code == code
