"""真实 MySQL 的知识库修订、撤回、并发与租户边界。"""

import asyncio

import httpx
import pytest
from test_core import core as core

from agent_platform.api.app import create_app
from agent_platform.api.dependencies import get_actor
from agent_platform.modules.identity.schemas import Permission
from agent_platform.modules.knowledge.schemas import (
    CreateArticle,
    CreateBase,
    ExpectedRevision,
    Search,
    UpdateArticle,
    UpdateBase,
)
from agent_platform.modules.knowledge.service import KnowledgeService
from agent_platform.shared.contracts import DomainError

pytestmark = pytest.mark.integration


async def test_pinned_customer_answers_with_citations_and_revocation(core):
    database, _, actor = core
    async with database.sessions() as session:
        service = KnowledgeService(session)
        base = await service.create(actor, CreateBase(name="客服", description="隔离问答库"))
        uid = base["id"]
        faq = await service.create_article(
            actor,
            uid,
            CreateArticle(
                question="怎样查看订单？",
                aliases=["订单历史"],
                answer="在订单记录查看。",
                source="客服手册第 3 条",
            ),
        )
        ref = faq["id"]
        assert (await service.list_bases(actor, q="客服", offset=0, limit=1))["items"][0][
            "article_count"
        ] == 1
        hit = await service.search(actor, uid, Search(query="订单历史？", revision=2))
        assert hit["matched"] and hit["answer"] == faq["answer"]
        assert hit["citations"][0]["source"] == faq["source"]
        assert hit["citations"][0]["article_revision"] == 1
        assert hit["citations"][0]["knowledge_base_revision"] == 2
        assert not (await service.search(actor, uid, Search(query="订单历史为什么为空？")))[
            "matched"
        ]
        await service.edit_article(
            actor, uid, ref, UpdateArticle(expected_revision=1, answer="查看我的订单。")
        )
        assert (await service.search(actor, uid, Search(query="订单历史", revision=2)))[
            "answer"
        ] == faq["answer"]
        latest = await service.search(actor, uid, Search(query="订单历史"))
        assert latest["answer"] == "查看我的订单。"
        assert latest["citations"][0]["article_revision"] == 2
        assert (await service.article(actor, uid, ref, revision=2))["answer"] == faq["answer"]
        with pytest.raises(DomainError, match="内容已被修改"):
            await service.edit_article(
                actor, uid, ref, UpdateArticle(expected_revision=1, enabled=False)
            )
        await service.create_article(
            actor, uid, CreateArticle(question="如何找订单", aliases=["订单历史"], answer="二条")
        )
        assert (await service.search(actor, uid, Search(query="订单历史")))["reason"] == "AMBIGUOUS"
        await service.edit_article(
            actor, uid, ref, UpdateArticle(expected_revision=2, enabled=False)
        )
        old = await service.search(actor, uid, Search(query="订单历史", revision=2))
        assert old == {"matched": False, "reason": "NO_MATCH", "answer": None, "citations": []}
        await service.edit_article(actor, uid, ref, ExpectedRevision(expected_revision=3))
        assert (await service.versions(actor, uid, offset=0, limit=10))["total"] == 6
        with pytest.raises(DomainError) as foreign:
            await service.lookup(
                tenant_id=f"{actor.tenant_id}-other", base_id=uid, revision=2, query="订单历史"
            )
        assert foreign.value.status_code == 404
        readonly = actor.model_copy(
            update={"permissions": frozenset({Permission.READ}), "is_admin": False}
        )
        with pytest.raises(DomainError) as forbidden:
            await service.create(readonly, CreateBase(name="禁止创建"))
        assert forbidden.value.status_code == 403
        await service.update(actor, uid, UpdateBase(expected_revision=6, enabled=False))
        with pytest.raises(DomainError, match="停用"):
            await service.require_revision(tenant_id=actor.tenant_id, base_id=uid, revision=2)
        await service.delete(actor, uid, ExpectedRevision(expected_revision=7))
        assert (await service.article(actor, uid, ref, revision=2))["answer"] == faq["answer"]
        assert (await service.list_bases(actor, q="", offset=0, limit=1))["total"] == 0


async def test_two_article_edits_do_not_overwrite_other_articles(core):
    database, _, actor = core
    async with database.sessions() as session:
        base = await KnowledgeService(session).create(actor, CreateBase(name="并发测试"))

    async def add(question):
        async with database.sessions() as session:
            await KnowledgeService(session).create_article(
                actor, base["id"], CreateArticle(question=question, answer="已登记答复")
            )

    await asyncio.gather(add("问题一"), add("问题二"))
    async with database.sessions() as session:
        service = KnowledgeService(session)
        assert (await service.detail(actor, base["id"]))["revision"] == 3
        assert (await service.articles(actor, base["id"], q="", offset=0, limit=5))["total"] == 2


async def test_knowledge_http_contract(core):
    """HTTP 路由先要求身份，拒绝越权和注入租户字段，并返回可跟进的问答引用。"""
    database, settings, actor = core
    app = create_app(settings)
    app.state.database = database
    prefix = "/admin/riskcenter/knowledge-bases"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://127.0.0.1"
    ) as client:
        assert (await client.get(prefix)).status_code == 401
        app.dependency_overrides[get_actor] = lambda: actor
        assert (
            await client.post(prefix, json={"name": "企图指定租户", "tenant_id": "x"})
        ).status_code == 422
        base = await client.post(prefix, json={"name": "客服知识库"})
        assert base.status_code == 201
        path = f"{prefix}/{base.json()['id']}"
        faq = await client.post(
            path + "/articles", json={"question": "如何反馈？", "answer": "联系客服。"}
        )
        assert faq.status_code == 201
        hit = await client.post(path + "/search", json={"query": "如何反馈"})
        citation = hit.json()["citations"][0]
        original = await client.get(
            f"{path}/articles/{citation['article_id']}",
            params={"revision": citation["knowledge_base_revision"]},
        )
        assert original.json()["answer"] == hit.json()["answer"]
        stale = await client.request("DELETE", path, json={"expected_revision": 1})
        assert stale.status_code == 409
