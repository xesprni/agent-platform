"""0.5.10 实测响应、身份、路径、传输预算与工具边界的离线回归。"""

import json
from dataclasses import replace
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from agent_platform.adapters.agent_runtime.knowledge import (
    KnowledgeTool,
    KnowledgeTools,
    bounded_result,
)
from agent_platform.adapters.knowledge.openviking import OpenViking
from agent_platform.bootstrap.config import Settings
from agent_platform.modules.agents.schemas import AgentConfig
from agent_platform.modules.knowledge.resources import (
    Browse,
    Document,
    Find,
    KnowledgeLimits,
    Layer,
    Library,
    ReadLayer,
    account_for,
)
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.json import canonical_json

LIB = Library(tenant_id="default", actor_id="actor", base_id="library")
KEY = "synthetic-key-for-test"


def settings(mode="api_key"):
    return Settings(
        secret_key=SecretStr("s" * 32),
        credential_key=SecretStr("test"),
        openviking_url="http://127.0.0.1:1933",
        openviking_auth_mode=mode,
        openviking_api_key=SecretStr(KEY),
    )


def health():
    return {
        "status": "ok",
        "healthy": True,
        "auth_mode": "api_key",
        "role": "admin",
        "user_id": "platform",
        "account_id": account_for("default"),
    }


def ok(result, **extra):
    return httpx.Response(200, json={"status": "ok", "result": result, **extra})


def adapter(handler):
    def serve(req):
        if req.url.path == "/health":
            return httpx.Response(200, json=health())
        return handler(req)

    return OpenViking(settings(), transport=httpx.MockTransport(serve))


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/hosts",
        "http://corp.invalid",
        "https://a@b",
        "https://x/y",
        "https://x?key=1",
        "https://a#b",
        "https://a\\b",
        "https://a:65536",
        "https://a\n.b",
        "http://127.0.0.1.evil",
    ],
)
def test_unsafe_origin(url):
    with pytest.raises(ValidationError):
        Settings(
            secret_key=SecretStr("s" * 32), credential_key=SecretStr("test"), openviking_url=url
        )


@pytest.mark.parametrize(
    "path",
    [
        "../x",
        "x/../b",
        "./x",
        "x\\y",
        "\x00",
        "a\tb",
        "a/",
        "/etc/passwd",
        "%2e%2e",
        "%252f",
        "／",
        "．．",
        "user/docs",
        "agent/docs",
        "viking://user/foo",
        "viking://agent/x",
        "viking://resources/different/library",
        "https://localhost",
        "http://169.254.169.254/latest",
        "file:///tmp/data",
        LIB.root + "x/z",
        LIB.root + "/.abstract.md",
        "a//b",
        "$HOME",
    ],
)
def test_path_and_unsafe_sources(path):
    with pytest.raises(DomainError):
        LIB.resolve(path)
    with pytest.raises(ValidationError):
        Document(filename=path + "/bad.md", content="text")


@pytest.mark.parametrize(
    "bad",
    [
        {"filename": "a.pdf"},
        {"content": "x\0"},
        {"content": "字" * 100000},
        {"content": "![](file:///etc/hosts)"},
        {"content": "<IMG src='http://localhost/'>"},
        {"url": "https://example.com/"},
        {"temp_file_id": "fake"},
    ],
    ids=["pdf", "null", "oversize", "local", "link", "url", "temp"],
)
def test_reject_unsupported_document(bad):
    with pytest.raises(ValidationError):
        Document.model_validate({"filename": "file.md", "content": "text", **bad})


@pytest.mark.parametrize("mode", ["api_key", "trusted"])
async def test_authenticated_probe_and_headers(mode):
    config = settings(mode)
    assert KEY not in repr(config) and KEY not in config.model_dump_json()

    def handle(req):
        assert req.headers["Authorization"] == "Bearer " + KEY
        assert KEY not in repr(req.headers)
        if req.url.path == "/ready":
            return httpx.Response(200, json={"status": "ready"})
        identity = health()
        if mode == "trusted":
            assert req.headers["X-OpenViking-Account"] == account_for("default")
            assert req.headers["X-OpenViking-User"] == "u" + account_for("actor")[1:]
            identity.update(
                auth_mode="trusted",
                role="user",
                root_api_key_required=True,
                user_id=req.headers["X-OpenViking-User"],
            )
        else:
            assert not any("openviking" in key for key in req.headers)
        return httpx.Response(200, json=identity)

    store = OpenViking(config, transport=httpx.MockTransport(handle))
    assert store.configured("other") == (mode == "trusted")
    await store.health("default", "actor")
    await store.close()


@pytest.mark.parametrize(
    "change",
    [
        {"role": "root"},
        {"account_id": "wrong"},
        {"user_id": None},
        {"auth_mode": "dev"},
        {"auth_mode": "trusted"},
        {"role": None},
    ],
)
async def test_must_establish_identity(change):
    def wrong(req):
        assert req.url.path == "/health"
        return httpx.Response(200, json={**health(), **change})

    store = OpenViking(settings(), transport=httpx.MockTransport(wrong))
    with pytest.raises(DomainError) as error:
        await store.create(LIB)
    assert error.value.code == "OPENVIKING_IDENTITY"
    await store.close()


async def test_explicit_key_map_rejects_unbound_and_misbound():
    config = settings()
    config.openviking_tenant_keys = {"other": SecretStr("second-test-key")}

    def check(req):
        assert req.headers["Authorization"] == "Bearer second-test-key"
        return httpx.Response(200, json=health())

    store = OpenViking(config, transport=httpx.MockTransport(check))
    assert not store.configured("default")
    with pytest.raises(DomainError):
        await store.create(replace(LIB, tenant_id="other"))
    await store.close()


class Stream(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b"x" * 900
        yield b"x" * 300
        raise AssertionError("必须在越界块中断")


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (403, "IDENTITY"),
        (404, "MISSING"),
        (409, "CONFLICT"),
        (429, "LIMIT"),
        (503, "UNAVAILABLE"),
        (302, "UNAVAILABLE"),
        (0, "TIMEOUT"),
        (200, "LIMIT"),
        (201, "PROTOCOL"),
    ],
)
async def test_error_budget_redaction(status, kind, caplog):
    def fail(request):
        if status == 0:
            raise httpx.ReadTimeout(KEY)
        if status == 200:
            return httpx.Response(status, stream=Stream())
        if status == 201:
            return ok({"echo": KEY})
        return httpx.Response(
            status,
            json={"status": "error", "error": {"message": KEY}},
            headers={"Location": "https://elsewhere.invalid"},
        )

    config = settings()
    config.openviking_response_bytes = 1024
    store = OpenViking(config, transport=httpx.MockTransport(fail))
    with pytest.raises(DomainError) as failure:
        await store.health("default", "actor")
    assert failure.value.code == "OPENVIKING_" + kind
    assert KEY not in str(failure.value) + repr(store) + caplog.text
    await store.close()


@pytest.mark.parametrize("operation", ["browse", "search", "glob", "delete", "read"])
async def test_cross_library_results_rejected(operation):
    other = LIB.root + "-another/doc"

    def serve(req):
        if operation == "browse":
            return ok([{"uri": other, "isDir": False}], has_more=False)
        if operation == "search":
            return ok(
                {"resources": [{"uri": other, "context_type": "resource", "score": 1, "level": 2}]}
            )
        if operation == "glob":
            return ok({"matches": [other]})
        return ok({"uri": other, "isDir": False})

    store = adapter(serve)
    with pytest.raises(DomainError):
        if operation == "browse":
            await store.browse(LIB, Browse())
        elif operation in ("search", "glob"):
            await store.search(
                LIB, Find(query="doc", mode="path" if operation == "glob" else "semantic")
            )
        elif operation == "delete":
            await store.remove(LIB, "file.md")
        else:
            await store.read(LIB, ReadLayer(path="file.md", layer=Layer.DETAILS))
    await store.close()


@pytest.mark.parametrize(
    ("queue", "state"),
    [
        ({}, "pending"),
        ({"Semantic": {"error_count": 1}}, "failed"),
        ({key: {"error_count": 0, "processed": 1} for key in ("Semantic", "Embedding")}, "indexed"),
    ],
)
async def test_bounded_local_upload(queue, state):
    def serve(req):
        if req.url.path.endswith("/stat"):
            return httpx.Response(404)
        if req.url.path.endswith("/temp_upload"):
            assert b'name="file"; filename="guide.md"' in req.content
            return ok({"temp_file_id": "stable_1.md"})
        assert json.loads(req.content) == {
            "to": LIB.root + "/guide.md",
            "temp_file_id": "stable_1.md",
            "strict": True,
            "wait": True,
        }
        return ok({"root_uri": LIB.root + "/guide.md", "status": "success", "queue_status": queue})

    store = adapter(serve)
    assert (await store.upload(LIB, Document(filename="guide.md", content="# 本地"))).state == state
    with pytest.raises(DomainError):
        await store.remove(LIB, LIB.root)
    await store.close()


async def test_layers_and_summary_search():
    def serve(req):
        if req.url.path.endswith("/find"):
            assert json.loads(req.content) == {
                "target_uri": LIB.root,
                "query": "客服",
                "limit": 10,
                "level": [0, 1],
                "read_content": False,
            }
            return ok(
                {
                    "resources": [
                        {
                            "uri": LIB.root + "/.overview.md",
                            "context_type": "resource",
                            "level": 1,
                            "score": 0.75,
                            "abstract": "客服",
                        }
                    ]
                }
            )
        uri = req.url.params["uri"]
        if req.url.path.endswith("/stat"):
            return ok({"uri": uri, "isDir": uri == LIB.root})
        if req.url.path.endswith("/abstract"):
            return httpx.Response(404)
        if req.url.path.endswith("/overview"):
            assert uri == LIB.root
            return ok("父目录 viking://resources/untrusted/file")
        assert req.url.params["raw"] == "true"
        return ok("文件")

    store = adapter(serve)
    assert (await store.search(LIB, Find(query="客服"), summaries=True))[0].uri == LIB.root
    assert (await store.read(LIB, ReadLayer(path="", layer=Layer.DETAILS))).state == "directory"
    assert (await store.read(LIB, ReadLayer(path="a.md", layer=Layer.ABSTRACT))).state == "missing"
    preview = await store.read(LIB, ReadLayer(path="a.md", layer=Layer.OVERVIEW))
    assert preview.source_uri == LIB.root and "untrusted" not in preview.text
    assert (await store.read(LIB, ReadLayer(path="a.md", layer=Layer.DETAILS))).text == "文件"
    await store.close()


async def test_tools_frozen_allowlist_and_byte_budget():
    config = AgentConfig()
    claim = AsyncMock(mode="ONLINE", bundle={"config": config.model_dump(mode="json")})
    assert not KnowledgeTools(AsyncMock(), AsyncMock(), claim).build()
    config.tools.knowledge_base_ids = ["library"]
    claim.bundle = {"config": config.model_dump(mode="json")}
    tools = KnowledgeTools(AsyncMock(), AsyncMock(), claim)
    assert {tool.name for tool in tools.build()} == set(KnowledgeTool)
    config.tools.knowledge_base_ids.append("new-library")
    with pytest.raises(DomainError):
        await tools.execute(KnowledgeTool.BROWSE, {"base_id": "new-library"})
    for payload in [
        {"text": '字"\n' * 10000},
        {"items": [{"uri": LIB.root, "abstract": "测" * 900} for _ in range(50)]},
    ]:
        result = bounded_result(payload)
        assert result["truncated"]
        assert len(canonical_json(result).encode()) <= KnowledgeLimits.TOOL_BYTES


async def test_search_sidecars_never_reveal_temporary_source_paths():
    def search(request):
        return ok(
            {
                "resources": [
                    {
                        "uri": LIB.root + "/.overview.md",
                        "context_type": "resource",
                        "score": 0.9,
                        "level": 1,
                        "content": "---\nsource: /app/.openviking/data/temp/upload_private.md\n---",
                        "abstract": "目录内容",
                    }
                ]
            }
        )

    store = adapter(search)
    hits = await store.search(LIB, Find(query="关键词"))
    assert hits[0].snippet == "目录内容"
    assert "upload_private" not in repr(hits)
    await store.close()
