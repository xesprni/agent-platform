"""使用正式 MySQL 租户验证客服节点固定版本、运行 Trace 及实时撤权。"""

import pytest
from sqlalchemy import select
from test_application_open_api import application_qa as application_qa
from test_application_open_api import registered
from test_core import core as core
from test_workflow_triggers import create_trigger, event

from agent_platform.bootstrap.database import new_id
from agent_platform.bootstrap.runtime import Runtime
from agent_platform.entrypoints.worker.execution import WorkerExecutor
from agent_platform.modules.changes.schemas import PublishCommand
from agent_platform.modules.changes.service import RuleService
from agent_platform.modules.identity.authorization import AuthorizationReader
from agent_platform.modules.identity.models import Identity
from agent_platform.modules.knowledge.schemas import (
    CreateArticle,
    CreateBase,
    UpdateArticle,
    UpdateBase,
)
from agent_platform.modules.knowledge.service import KnowledgeService
from agent_platform.modules.runs.models import Run
from agent_platform.modules.runs.replay import ReplayCommand, ReplayService
from agent_platform.modules.runs.schemas import GenericRunCommand
from agent_platform.modules.runs.service import RunService

pytestmark = pytest.mark.integration


def knowledge_bundle(base_id):
    return {
        "schema_version": 2,
        "graph": {
            "nodes": [
                {
                    "id": "faq",
                    "kind": "knowledge",
                    "config": {
                        "knowledge": {"base_id": base_id, "revision": 2},
                        "output_schema": {"type": "object"},
                    },
                    "bindings": {"query": "request.question"},
                },
                {"id": "output", "kind": "output", "bindings": {"reply": "nodes.faq"}},
            ]
        },
    }


async def test_real_pinned_knowledge_lookup_and_revocation(core):
    db, settings, actor = core
    question = "如何找到自己的工单？"
    async with db.sessions() as session:
        service = KnowledgeService(session)
        base = await service.create(actor, CreateBase(name="客服测试"))
        article = await service.create_article(
            actor,
            base["id"],
            CreateArticle(question=question, answer="查看工单记录。", source="客服手册"),
        )
        await service.edit_article(
            actor, base["id"], article["id"], UpdateArticle(expected_revision=1, answer="新版说明")
        )

    snapshot = knowledge_bundle(base["id"])
    runs = RunService(db, settings)
    runtime = Runtime(db, settings)

    async def simulate():
        accepted = await runs.submit_generic(
            GenericRunCommand(
                kind="SIMULATION",
                request_id=new_id(),
                scenario="kb-test",
                business_id=new_id(),
                payload={"question": question},
                snapshot=snapshot,
            ),
            actor,
        )
        await WorkerExecutor(db, settings, runtime).execute(accepted.uid, "SIMULATION")
        return await runs.get(accepted.uid, actor)

    try:
        first = await simulate()
        assert first.status == "SUCCEEDED", first.error
        reply = first.result["reply"]
        assert reply["answer"] == "查看工单记录。"
        assert reply["citations"][0]["knowledge_base_revision"] == 2
        assert first.trace[0]["output"] == reply
        async with db.sessions() as session:
            await KnowledgeService(session).update(
                actor, base["id"], UpdateBase(expected_revision=3, enabled=False)
            )
        after_disable = await simulate()
        assert after_disable.status == "FAILED"
        assert after_disable.error["code"] == "KNOWLEDGE_DISABLED"
        replay = await ReplayService(db, settings).evaluate(
            ReplayCommand(source_run_id=first.uid, idempotency_key=new_id()), actor
        )
        assert replay["status"] == "SUCCEEDED", replay["error"]
        assert replay["result"] == first.result
        assert replay["coverage"]["covered_data_nodes"] == 1
    finally:
        await runtime.close()


async def test_http_application_executes_only_workflow_bound_knowledge(application_qa):
    db, settings, client, admin, policy_id = application_qa
    base = await client.post(
        "/admin/riskcenter/knowledge-bases", headers=admin, json={"name": "HTTP 触发测试知识库"}
    )
    assert base.status_code == 201, base.text
    base_id = base.json()["id"]
    create = await client.post(
        f"/admin/riskcenter/knowledge-bases/{base_id}/articles",
        headers=admin,
        json={
            "question": "如何查看已有工单？",
            "answer": "通过工单记录查看。",
            "source": "客服说明",
        },
    )
    assert create.status_code == 201, create.text
    change = await client.post(
        f"/admin/riskcenter/policies/{policy_id}/changes",
        headers=admin,
        json={"base_version": 1, "bundle": knowledge_bundle(base_id)},
    )
    assert change.status_code == 201, change.text
    change_id = change.json()["id"]
    for operation in ["check", "submit-review", "approve"]:
        response = await client.post(
            f"/admin/riskcenter/changes/{change_id}/{operation}",
            headers=admin,
            json={"expected_revision": 1},
        )
        assert response.is_success, response.text
    async with db.sessions() as session:
        identity = await session.scalar(
            select(Identity).where(
                Identity.tenant_id == settings.bootstrap_tenant_id, Identity.is_admin.is_(True)
            )
        )
        actor = await AuthorizationReader(session).actor(identity)
        await RuleService(session, settings).publish(
            change_id, PublishCommand(idempotency_key=new_id()), actor
        )
    app, credential = await registered(application_qa)
    trigger, _ = await create_trigger(application_qa, app)
    auth = {"Authorization": f"Bearer {credential['client_secret']}"}
    directory = await client.get("/admin/riskcenter/knowledge-bases", headers=auth)
    assert directory.status_code in {401, 403}
    source = await client.post(
        trigger["endpoint"],
        headers=auth,
        json={**event(), "data": {"question": "如何查看已有工单？"}},
    )
    assert source.status_code == 202, source.text
    run_id = source.json()["run_id"]
    runtime = Runtime(db, settings)
    try:
        await WorkerExecutor(db, settings, runtime).execute(run_id)
    finally:
        await runtime.close()
    async with db.sessions() as session:
        run = await session.scalar(select(Run).where(Run.uid == run_id))
        assert "read" not in run.permissions
        assert run.status == "SUCCEEDED", run.error
        assert run.result["reply"]["answer"] == "通过工单记录查看。"
        assert run.result["reply"]["citations"][0]["knowledge_base_id"] == base_id
