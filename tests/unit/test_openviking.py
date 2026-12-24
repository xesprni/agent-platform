"""0.5.10 实测响应、身份、路径、传输预算与工具边界的离线回归。"""

import asyncio
import json
import socket
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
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
        openviking_api_key=SecretStr(KEY) if mode == "api_key" else None,
        openviking_trusted_key=SecretStr(KEY) if mode == "trusted" else None,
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
        "https://0.1.2.3",
        "https://metadata",
        "https://instance-data.ec2.internal",
        "https://metadata.tencentyun.com",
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
        "ｕｓｅｒ/docs",
        "ＡＧＥＮＴ/docs",
        "ａ..b",
        "．guide",
        "docs．",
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
        {"content": "[附件](data:text/html,内容)"},
        *(
            {"content": "<" + tag + " />"}
            for tag in ("sVg", "iframe", "picture", "object", "embed")
        ),
        {"content": "<IMG src='http://localhost/'>"},
        {"url": "https://example.com/"},
        {"temp_file_id": "fake"},
    ],
    ids=[
        "pdf",
        "null",
        "oversize",
        "local",
        "data",
        "svg",
        "iframe",
        "picture",
        "object",
        "embed",
        "link",
        "url",
        "temp",
    ],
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
    config.openviking_api_key = None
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
        (None, "pending"),
        ({"Semantic": None, "Embedding": None}, "pending"),
        *(
            (
                {
                    key: {"processed": 1, "error_count": 0, **change}
                    for key in ("Semantic", "Embedding")
                },
                "pending",
            )
            for change in (
                {"pending": 1},
                {"remaining": 2},
                {"in_progress": 1},
                {"error_count": False},
                {"error_count": 0.0},
            )
        ),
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


@pytest.mark.parametrize(
    "overrides",
    [
        {"openviking_auth_mode": "trusted", "openviking_api_key": KEY},
        {"openviking_auth_mode": "trusted", "openviking_tenant_keys": {"a": KEY}},
        {"openviking_trusted_key": KEY},
        {"openviking_api_key": KEY, "openviking_tenant_keys": {"a": KEY}},
        {"openviking_tenant_keys": {"a": "short"}},
        {"openviking_api_key": "has space"},
        {"openviking_api_key": "a" * 2049},
        {"openviking_auth_mode": "trusted", "openviking_trusted_key": "中文凭据"},
    ],
)
def test_mutually_exclusive_credentials(overrides):
    with pytest.raises(ValidationError) as exc:
        Settings(
            _env_file=None,
            secret_key=SecretStr("s" * 32),
            credential_key=SecretStr("test"),
            **overrides,
        )
    assert KEY not in str(exc.value)


@pytest.mark.parametrize("bad", ["", "x" * 37])
def test_binding_length(bad):
    with pytest.raises(ValidationError):
        AgentConfig.model_validate({"tools": {"knowledge_base_ids": [bad]}})


async def test_blocked_dns_never_dials(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **kw: [
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", (host, 443))
            for host in ("10.1.1.1", "169.254.169.254")
        ],
    )
    config = settings()
    config.openviking_url = "https://kb.invalid"
    store = OpenViking(config, transport=httpx.MockTransport(lambda _: pytest.fail("不应拨号")))
    with pytest.raises(DomainError, match="不可用"):
        await store.create(LIB)
    await store.close()


@pytest.mark.parametrize(
    ("status", "code", "expected"),
    [
        (400, "NOT_FOUND", "MISSING"),
        (400, "ALREADY_EXISTS", "CONFLICT"),
        (400, "PERMISSION_DENIED", "IDENTITY"),
        (422, "RESOURCE_EXHAUSTED", "LIMIT"),
        (503, "NOT_FOUND", "UNAVAILABLE"),
        (400, "DEADLINE_EXCEEDED", "TIMEOUT"),
    ],
)
async def test_http_error_body_classification(status, code, expected):
    store = adapter(
        lambda req: httpx.Response(status, json={"error": {"code": code, "message": KEY}})
    )
    with pytest.raises(DomainError) as failure:
        await store.browse(LIB, Browse())
    assert failure.value.code == "OPENVIKING_" + expected
    assert KEY not in str(failure.value)
    await store.close()


async def test_encoding_and_error_limit():
    class StreamedError(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b" " * (64 * 1024)
            yield b"x"
            pytest.fail("错误响应超限时应立即停止读取")

    replies = iter(
        [
            httpx.Response(
                200,
                json={"status": "ok", "result": None},
                headers={"content-encoding": " IDentity "},
            ),
            httpx.Response(200, stream=Stream(), headers={"content-encoding": "gzip"}),
            httpx.Response(503, stream=StreamedError()),
        ]
    )
    store = adapter(lambda req: next(replies))
    assert not (await store.browse(LIB, Browse())).items
    for code in ("OPENVIKING_PROTOCOL", "OPENVIKING_UNAVAILABLE"):
        with pytest.raises(DomainError) as failure:
            await store.browse(LIB, Browse())
        assert failure.value.code == code
    await store.close()


async def test_slow_stream_total_timeout():
    class Slow(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(8):
                await asyncio.sleep(0.2)
                yield b" "

    config = settings()
    config.openviking_timeout_seconds = 1
    store = OpenViking(
        config, transport=httpx.MockTransport(lambda req: httpx.Response(200, stream=Slow()))
    )
    with pytest.raises(DomainError) as failure:
        await store.browse(LIB, Browse())
    assert failure.value.code == "OPENVIKING_TIMEOUT"
    await store.close()


async def test_optional_null_fields_and_sidecars():
    uri = LIB.root + "/目录"
    replies = iter(
        [
            ok([{"uri": uri, "abstract": None, "isDir": True, "rel_path": None}], has_more=None),
            ok({"uri": uri, "isDir": True}),
            ok(None),
            ok({"matches": None}),
            ok({"matches": [uri + "/.abstract.md", uri + "/.overview.md", uri + "/"]}),
            ok({"resources": None}),
            ok(None),
            ok(
                {
                    "resources": [
                        {
                            "level": 2,
                            "abstract": None,
                            "content": None,
                            "context_type": "resource",
                            "score": 0.7,
                            "uri": uri,
                        }
                    ]
                }
            ),
            ok({"matches": [LIB.root + "-evil/.overview.md"]}),
        ]
    )
    store = adapter(lambda req: next(replies))
    assert (await store.browse(LIB, Browse(tree=True))).items[0].abstract == ""
    assert (await store.read(LIB, ReadLayer(path=uri, layer="L0"))).state == "missing"
    query = Find(mode="path", query="目录")
    assert await store.search(LIB, query) == []
    assert [item.uri for item in await store.search(LIB, query)] == [uri]
    for _ in range(2):
        assert await store.search(LIB, Find(query="问题")) == []
    assert (await store.search(LIB, Find(query="问题")))[0].snippet == ""
    with pytest.raises(DomainError):
        await store.search(LIB, query)
    await store.close()


async def test_identity_ttl_isolation_and_failure(monkeypatch):
    from agent_platform.adapters.knowledge import openviking

    now = [10.0]
    monkeypatch.setattr(openviking, "time", SimpleNamespace(monotonic=lambda: now[0]))
    config = settings()
    count = 0

    def handle(request):
        nonlocal count
        if request.url.path == "/health":
            count += 1
            if count == 5:
                return httpx.Response(403)
            return httpx.Response(200, json=health())
        return ok([], has_more=False)

    store = OpenViking(config, transport=httpx.MockTransport(handle))
    await store.browse(LIB, Browse())
    await store.browse(LIB, Browse())
    assert count == 1
    await store.browse(replace(LIB, actor_id="another"), Browse())
    assert count == 2
    config.openviking_api_key = SecretStr("rotated-key")
    await store.browse(LIB, Browse())
    assert count == 3
    now[0] += config.openviking_identity_ttl_seconds
    await store.browse(LIB, Browse())
    assert count == 4
    config.openviking_api_key = None
    config.openviking_tenant_keys = {
        "other": SecretStr("rotated-key"),
        "default": SecretStr("rotated-key"),
    }
    for _ in range(2):
        with pytest.raises(DomainError):
            await store.browse(replace(LIB, tenant_id="other"), Browse())
    assert count == 6
    await store.close()


async def test_writes_reserve_read_capacity():
    config = settings()
    config.openviking_max_connections = 2
    config.openviking_write_concurrency = 1
    release = asyncio.Event()
    started = asyncio.Event()
    writes = 0

    async def handle(request):
        nonlocal writes
        if request.url.path == "/health":
            return httpx.Response(200, json=health())
        if request.url.path.endswith("mkdir"):
            writes += 1
            started.set()
            await release.wait()
            return ok({"uri": LIB.root})
        return ok([], has_more=False)

    store = OpenViking(config, transport=httpx.MockTransport(handle))
    tasks = [asyncio.create_task(store.create(LIB)) for _ in range(2)]
    try:
        await asyncio.wait_for(started.wait(), 1)
        assert not (await asyncio.wait_for(store.browse(LIB, Browse()), 1)).items
        assert writes == 1
    finally:
        release.set()
        await asyncio.gather(*tasks)
        await store.close()
    assert writes == 2


async def test_first_large_summary_preserves_uri_and_ceiling():
    large = "超" * 40000
    output = bounded_result(
        {"items": [{"uri": LIB.root, "overview": large, "abstract": large}], "has_more": True}
    )
    assert output["items"][0]["uri"] == LIB.root and output["items"][0]["abstract"]
    assert (
        output["truncated"]
        and len(json.dumps(output, ensure_ascii=False).encode()) <= KnowledgeLimits.TOOL_BYTES
    )
    store = adapter(
        lambda req: ok(
            [{"uri": LIB.root + "/x", "abstract": large, "isDir": False}], has_more=False
        )
    )
    assert len((await store.browse(LIB, Browse())).items[0].abstract) == KnowledgeLimits.SUMMARY
    await store.close()


async def test_agent_read_remaining_deadline():
    from agent_platform.adapters.agent_runtime.knowledge import _Browse

    config = AgentConfig()
    claim = SimpleNamespace(
        bundle={"config": config.model_dump()},
        context=SimpleNamespace(deadline=datetime.now(UTC) + timedelta(milliseconds=25)),
    )
    store = AsyncMock()

    async def slow(*args):
        await asyncio.sleep(5)

    store.browse.side_effect = slow
    tools = KnowledgeTools(AsyncMock(), store, claim)
    with pytest.raises(DomainError) as failure:
        await asyncio.wait_for(tools._read(LIB, _Browse(base_id=LIB.base_id)), 1)
    assert failure.value.code == "AGENT_TIME_BUDGET"


@pytest.mark.parametrize("chunked", [True, False])
async def test_document_specific_body_budget(chunked):
    from fastapi import HTTPException

    from agent_platform.api.middleware.body_budget import RequestBodyBudgetMiddleware

    maximum = 1024 * 1024

    async def read(scope, receive, send):
        while (await receive())["more_body"]:
            pass

    sink = AsyncMock()
    middleware = RequestBodyBudgetMiddleware(read, maximum * 4, 5)
    scope = {
        "type": "http",
        "headers": [] if chunked else [(b"content-length", str(maximum + 1).encode())],
        "path": "/admin/platform/knowledge-bases/spaces/id/documents",
    }
    receive = AsyncMock(
        side_effect=[
            {"type": "http.request", "body": b"x" * maximum, "more_body": True},
            {"type": "http.request", "body": b"y", "more_body": False},
        ]
    )
    if chunked:
        with pytest.raises(HTTPException) as exc:
            await middleware(scope, receive, sink)
        assert exc.value.status_code == 413
    else:
        await middleware(scope, receive, sink)
        assert sink.call_args_list[0].args[0]["status"] == 413
        receive.assert_not_called()


async def test_missing_health_does_not_confirm_remote_deletion():
    requests = []

    def no_health(request):
        requests.append(request.url.path)
        return httpx.Response(404)

    store = OpenViking(settings(), transport=httpx.MockTransport(no_health))
    with pytest.raises(DomainError) as exc:
        await store.remove(LIB, "", whole=True)
    assert exc.value.code == "OPENVIKING_IDENTITY"
    assert requests == ["/health"]
    await store.close()


async def test_no_credentials_preserve_unconfigured_guide():
    for mode in ("trusted", "api_key"):
        config = Settings(
            _env_file=None,
            secret_key=SecretStr("s" * 32),
            credential_key=SecretStr("test"),
            openviking_auth_mode=mode,
            openviking_api_key="",
            openviking_trusted_key="",
        )
        store = OpenViking(config)
        assert not store.configured("default")
        with pytest.raises(DomainError) as exc:
            await store.health("default", "actor")
        assert exc.value.code == "OPENVIKING_UNCONFIGURED"
        await store.close()
