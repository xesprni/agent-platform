"""真实 MySQL 验证协作候选先筛选再分页，生效授权不受草稿变化影响。"""

from copy import deepcopy

import pytest
from sqlalchemy import delete, select
from test_core import core as core

from agent_platform.bootstrap.database import new_id
from agent_platform.modules.agents.models import AgentProfile, AgentProfileRevision
from agent_platform.modules.agents.profiles import AgentProfileService
from agent_platform.modules.agents.schemas import AgentListQuery, CreateAgentCommand
from agent_platform.shared.json import digest

pytestmark = pytest.mark.integration


async def test_collaboration_catalog_counts_only_active_authorized_profiles(core):
    database, settings, actor = core
    policy_id = new_id()
    config = CreateAgentCommand(name="目录测试").config.model_dump(mode="json")
    config["permissions"]["policy_ids"] = [policy_id]
    identifiers = []
    eligible = set()
    from identity_fixtures import ActorFixtureOptions, persisted_actor
    peer = await persisted_actor(database, ActorFixtureOptions(tenant_id=actor.tenant_id, username=new_id()))
    try:
        async with database.sessions.begin() as session:
            for case in [
                "valid",
                "draft_revoked",
                "disabled",
                "unpublished",
                "other_policy",
                "legacy_active",
                "unpinned",
                "private_peer",
                "other_tenant",
                "draft_only",
            ]:
                identifier = new_id()
                identifiers.append(identifier)
                if case in {"valid", "draft_revoked"}:
                    eligible.add(identifier)
                active = deepcopy(config)
                draft = deepcopy(config)
                if case == "other_policy":
                    active["permissions"]["policy_ids"] = [new_id()]
                if case == "legacy_active":
                    active["prompt"]["protocol_version"] = 1
                if case == "draft_revoked":
                    draft["permissions"]["policy_ids"] = []
                profile_row = AgentProfile(
                        uid=identifier,
                        tenant_id=new_id() if case == "other_tenant" else actor.tenant_id,
                        owner_id=peer.internal_id if case == "private_peer" else actor.internal_id,
                        visibility="private" if case == "private_peer" else "tenant",
                        name=case,
                        enabled=case != "disabled",
                        revision=2,
                        active_revision=None if case == "draft_only" else 1,
                    )
                session.add(profile_row)
                await session.flush()
                for revision, body in [(1, active), (2, draft)]:
                    session.add(
                        AgentProfileRevision(
                            profile_id=profile_row.id,
                            revision=revision,
                            schema_version=4,
                            config=body,
                            digest=digest(body),
                            creator_id=actor.internal_id,
                            published=revision == 1 and case != "unpublished",
                            dependency_bindings=None
                            if case == "unpinned" or revision == 2
                            else {"model_revision": 1},
                        )
                    )
        async with database.sessions() as session:
            service = AgentProfileService(session, settings)
            first = await service.list(actor, AgentListQuery(policy_id=policy_id, limit=1))
            second = await service.list(
                actor, AgentListQuery(policy_id=policy_id, limit=1, offset=1)
            )
            empty = await service.list(
                actor, AgentListQuery(policy_id=policy_id, limit=1, offset=2)
            )
            assert first["total"] == second["total"] == empty["total"] == 2
            assert {first["items"][0]["id"], second["items"][0]["id"]} == eligible
            assert empty["items"] == []
            assert (await service.list(actor, AgentListQuery(policy_id=new_id()))) == {
                "items": [],
                "total": 0,
            }
            assert (await service.list(actor, AgentListQuery()))["total"] == 8
            # 精确恢复不扫描目录页，也不能凭持久选择绕过当前协作资格。
            for identifier in identifiers:
                restored = await service.list(actor, AgentListQuery(
                    policy_id=policy_id, profile_id=identifier, limit=1))
                assert restored["total"] == (1 if identifier in eligible else 0)
                assert [item["id"] for item in restored["items"]] == (
                    [identifier] if identifier in eligible else [])
            assert (await service.list(actor, AgentListQuery(
                policy_id=policy_id, profile_id=new_id(), limit=1))) == {"items": [], "total": 0}
    finally:
        async with database.sessions.begin() as session:
            await session.execute(
                delete(AgentProfileRevision).where(AgentProfileRevision.profile_id.in_(select(AgentProfile.id).where(AgentProfile.uid.in_(identifiers))))
            )
            await session.execute(delete(AgentProfile).where(AgentProfile.uid.in_(identifiers)))
