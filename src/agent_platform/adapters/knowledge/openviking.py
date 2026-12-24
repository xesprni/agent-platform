"""OpenViking 0.5.10 REST 适配。每次操作重新验明账号，连接池随 Runtime 关闭。"""

import asyncio
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Final

import httpx
from pydantic import JsonValue, ValidationError

from agent_platform.bootstrap.config import Settings
from agent_platform.modules.knowledge.resources import (
    Browse,
    Document,
    Entry,
    Find,
    Hit,
    Imported,
    KnowledgeLimits,
    Layer,
    Library,
    Listing,
    Preview,
    ReadLayer,
    account_for,
    valid_segment,
)
from agent_platform.shared.contracts import DomainError
from agent_platform.shared.schemas import (
    JSON_OBJECT_ADAPTER,
    JSON_OBJECT_LIST_ADAPTER,
    STRING_LIST_ADAPTER,
    JsonObject,
)


def _protocol() -> DomainError:
    return DomainError("OPENVIKING_PROTOCOL", "知识服务响应格式异常", 502)


def _identity() -> DomainError:
    return DomainError("OPENVIKING_IDENTITY", "无法确认知识服务账号，请检查租户凭据及认证模式", 403)


def _failure(status: int, code: JsonValue) -> DomainError:
    if status in (401, 403) or code in ("UNAUTHENTICATED", "PERMISSION_DENIED"):
        return _identity()
    if status == 404 or code == "NOT_FOUND":
        return DomainError("OPENVIKING_MISSING", "资源或索引尚不可用", 404)
    if status == 409 or code == "ALREADY_EXISTS":
        return DomainError("OPENVIKING_CONFLICT", "同名资源已存在或正在处理", 409)
    if status in (408, 504) or code == "DEADLINE_EXCEEDED":
        return DomainError("OPENVIKING_TIMEOUT", "知识服务超时，请刷新核对处理结果", 504)
    if status in (413, 429) or code == "RESOURCE_EXHAUSTED":
        return DomainError(
            "OPENVIKING_LIMIT", "知识服务超过资源限制", status if status in (413, 429) else 429
        )
    if status in (400, 422) or code == "INVALID_ARGUMENT":
        return DomainError("OPENVIKING_INVALID", "知识服务拒绝了资源参数", 422)
    return DomainError("OPENVIKING_UNAVAILABLE", "知识服务暂不可用，请刷新核对处理结果", 503)


def _text(value: JsonValue) -> str:
    if not isinstance(value, str):
        raise _protocol()
    return value


def _projection(value: JsonValue) -> str:
    # 正文中的任意 Viking 链接不作为授权引用回显，所有可跟进的 URI 都单独投影。
    return re.sub(r"viking://[^\s)\]]+", "[资源链接]", _text(value), flags=re.I)


@dataclass(frozen=True)
class _Session:
    """仅在一次有总时限的操作内复用已校验的请求头，不修改共享客户端。"""

    client: httpx.AsyncClient
    settings: Settings = field(repr=False)
    headers: dict[str, str] = field(repr=False)

    async def send(
        self,
        method: str,
        route: str,
        *,
        params: dict[str, str | int | bool] | None = None,
        body: JsonObject | None = None,
        upload: Document | None = None,
    ) -> JsonObject:
        files = None
        if upload:
            mime = "text/plain" if upload.filename.lower().endswith(".txt") else "text/markdown"
            files = {"file": (upload.filename, upload.content.encode(), mime)}
        async with self.client.stream(
            method,
            route,
            params=params,
            json=body,
            files=files,
            headers=self.headers,
            follow_redirects=False,
        ) as response:
            # 禁用压缩，避免解压后再判断长度。无 Content-Length 或伪造长度仍逐块计数。
            maximum = self.settings.openviking_response_bytes
            if response.headers.get("content-encoding", "identity") != "identity":
                raise _protocol()
            raw = bytearray()
            length = response.headers.get("content-length", "")
            if length.isdecimal() and (len(length) > 10 or int(length) > maximum):
                raise _failure(413, None)
            async for chunk in response.aiter_bytes():
                if len(raw) + len(chunk) > maximum:
                    raise _failure(413, None)
                raw.extend(chunk)
            if not response.is_success:
                raise _failure(response.status_code, None)
            data = JSON_OBJECT_ADAPTER.validate_json(raw)
            if self.headers["Authorization"].removeprefix("Bearer ") in str(data):
                raise _protocol()
            if data.get("status") == "error":
                error = JSON_OBJECT_ADAPTER.validate_python(data.get("error"))
                raise _failure(response.status_code, error.get("code"))
            if data.get("status") != ("ready" if route == "/ready" else "ok"):
                raise _protocol()
            return data

    async def result(
        self, route: str, *, uri: str | None = None, body: JsonObject | None = None
    ) -> JsonObject:
        if uri is not None:
            data = await self.send("GET", route, params={"uri": uri})
        else:
            data = await self.send("POST", route, body=body)
        return JSON_OBJECT_ADAPTER.validate_python(data.get("result"))


class OpenViking:
    """每进程、每事件循环一个连接池。禁止代理继承、重定向、凭据降级和自动重试。"""

    LAYERS: Final = {Layer.ABSTRACT: "abstract", Layer.OVERVIEW: "overview", Layer.DETAILS: "read"}
    INDEX: Final = {0: ".abstract.md", 1: ".overview.md"}
    DIRECT_USER: Final = "platform"

    def __init__(
        self, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._settings = settings
        self._client = httpx.AsyncClient(
            base_url=settings.openviking_url or "",
            transport=transport,
            trust_env=False,
            headers={"Accept-Encoding": "identity"},
            timeout=settings.openviking_timeout_seconds,
            limits=httpx.Limits(max_connections=settings.openviking_max_connections),
        )

    async def close(self) -> None:
        """由宿主在当前循环退出前调用。"""
        await self._client.aclose()

    def _key(self, tenant_id: str) -> str:
        settings = self._settings
        secret = settings.openviking_api_key
        if settings.openviking_auth_mode == "api_key":
            if settings.openviking_tenant_keys:
                secret = settings.openviking_tenant_keys.get(tenant_id)
            elif tenant_id != settings.bootstrap_tenant_id:
                return ""
        return secret.get_secret_value() if secret else ""

    def configured(self, tenant_id: str) -> bool:
        """只检查当前租户，不暴露其他租户是否存在。"""
        return bool(self._settings.openviking_url and self._key(tenant_id))

    @asynccontextmanager
    async def _session(self, tenant_id: str, actor_id: str) -> AsyncIterator[_Session]:
        if not self.configured(tenant_id):
            raise DomainError("OPENVIKING_UNCONFIGURED", "请配置当前租户的知识服务与凭据", 503)
        key = self._key(tenant_id)
        if not re.fullmatch(r"[!-~]{8,2048}", key):
            raise _identity()
        mode = self._settings.openviking_auth_mode
        account = account_for(tenant_id)
        user = self.DIRECT_USER
        headers = {"Authorization": "Bearer " + key}
        if mode == "trusted":
            user = "u" + account_for(actor_id)[1:]
            headers.update({"X-OpenViking-Account": account, "X-OpenViking-User": user})
        session = _Session(self._client, self._settings, headers)
        try:
            async with asyncio.timeout(self._settings.openviking_timeout_seconds):
                identity = await session.send("GET", "/health")
                if (
                    identity.get("healthy") is not True
                    or identity.get("auth_mode") != mode
                    or identity.get("role") not in ("admin", "user")
                    or identity.get("account_id") != account
                    or identity.get("user_id") != user
                    or (mode == "trusted" and identity.get("root_api_key_required") is not True)
                ):
                    raise _identity()
                yield session
        except (TimeoutError, httpx.TimeoutException):
            raise _failure(504, None) from None
        except httpx.HTTPError:
            raise _failure(503, None) from None
        except (ValidationError, ValueError, RecursionError):
            raise _protocol() from None

    async def health(self, tenant_id: str, actor_id: str) -> None:
        """就绪要求身份与依赖均正常。"""
        async with self._session(tenant_id, actor_id) as session:
            await session.send("GET", "/ready")

    async def create(self, library: Library) -> None:
        """先创建唯一库根，成功后才允许在平台登记。"""
        async with self._session(library.tenant_id, library.actor_id) as session:
            result = await session.result("/api/v1/fs/mkdir", body={"uri": library.root})
            if result.get("uri") != library.root:
                raise _protocol()

    async def browse(self, library: Library, query: Browse) -> Listing:
        """目录只取 L0，校验所有子路径和相对路径，越权返回整页失败。"""
        uri = library.resolve(query.path)
        async with self._session(library.tenant_id, library.actor_id) as session:
            route = "/api/v1/fs/tree" if query.tree else "/api/v1/fs/ls"
            data = await session.send(
                "GET",
                route,
                params={
                    "uri": uri,
                    "limit": query.limit,
                    "offset": query.offset,
                    "include_abstract": True,
                },
            )
            items = []
            for row in JSON_OBJECT_LIST_ADAPTER.validate_python(data.get("result")):
                child = library.resolve(_text(row.get("uri")), absolute=True)
                relative = child.removeprefix(uri + "/")
                directory = row.get("isDir")
                if (
                    child != uri
                    and relative == child
                    or not isinstance(directory, bool)
                    or ("rel_path" in row and row["rel_path"] != relative)
                    or (not query.tree and "/" in relative)
                ):
                    raise _protocol()
                items.append(
                    Entry(
                        uri=child,
                        directory=directory,
                        abstract=_projection(row.get("abstract", "")),
                    )
                )
            more = data.get("has_more")
            if not isinstance(more, bool) or len(items) > query.limit:
                raise _protocol()
            return Listing(items=items, has_more=more)

    async def read(self, library: Library, query: ReadLayer) -> Preview:
        """先 stat 区分资源缺失和分层未生成。文件 L1 实际来自父目录。"""
        uri = library.resolve(query.path)
        async with self._session(library.tenant_id, library.actor_id) as session:
            stat = await session.result("/api/v1/fs/stat", uri=uri)
            directory = stat.get("isDir")
            if stat.get("uri") != uri or not isinstance(directory, bool):
                raise _protocol()
            source = uri
            if not directory and query.layer == Layer.OVERVIEW:
                source = library.resolve(uri.rsplit("/", 1)[0], absolute=True)
            if directory and query.layer == Layer.DETAILS:
                return Preview(uri=uri, source_uri=uri, layer=query.layer, state="directory")
            params: dict[str, str | int | bool] = {"uri": source}
            if query.layer == Layer.DETAILS:
                params["raw"] = True
            try:
                result = await session.send(
                    "GET", "/api/v1/content/" + self.LAYERS[query.layer], params=params
                )
                content = _projection(result.get("result", ""))
            except DomainError as error:
                if error.code != "OPENVIKING_MISSING" or query.layer == Layer.DETAILS:
                    raise
                content = ""
            return Preview(
                uri=uri,
                source_uri=source,
                layer=query.layer,
                state="available" if content else "missing",
                text=content,
            )

    @classmethod
    def _hit(cls, library: Library, row: JsonObject) -> Hit:
        level = row.get("level")
        score = row.get("score")
        if (
            type(level) is not int
            or level not in (0, 1, 2)
            or not isinstance(score, (float, int))
            or isinstance(score, bool)
            or row.get("context_type") != "resource"
        ):
            raise _protocol()
        uri = _text(row.get("uri"))
        if level in cls.INDEX:
            uri = uri.removesuffix("/" + cls.INDEX[level])
        uri = library.resolve(uri, absolute=True)
        summary = _projection(row.get("abstract", ""))
        # L0/L1 的内联 content 包含内部索引元数据和临时源路径，只能取公开摘要。
        snippet = summary
        if level == 2:
            snippet = _projection(row.get("content", "")) or summary
        return Hit(
            uri=uri,
            score=score,
            layer=tuple(Layer)[level],
            abstract=summary if level != 1 else "",
            overview=summary if level == 1 else "",
            snippet=snippet[: KnowledgeLimits.SNIPPET],
        )

    async def search(self, library: Library, query: Find, *, summaries: bool = False) -> list[Hit]:
        """Agent 严格只查 L0/L1。管理台按需取命中内容片段，不使用跨类型上下文搜索。"""
        async with self._session(library.tenant_id, library.actor_id) as session:
            if query.mode == "path":
                if not valid_segment(query.query):
                    raise DomainError("KNOWLEDGE_PATH", "请输入单个安全文件名", 422)
                result = await session.result(
                    "/api/v1/search/glob",
                    body={
                        "uri": library.root,
                        "pattern": "**/*" + query.query + "*",
                        "node_limit": query.limit,
                    },
                )
                matches = STRING_LIST_ADAPTER.validate_python(result.get("matches"))
                return [
                    Hit(uri=library.resolve(match.removesuffix("/"), absolute=True))
                    for match in matches
                ][: query.limit]
            body: JsonObject = {
                "target_uri": library.root,
                "query": query.query,
                "limit": query.limit,
                "read_content": not summaries,
            }
            if summaries:
                body["level"] = [0, 1]
            result = await session.result("/api/v1/search/find", body=body)
            rows = JSON_OBJECT_LIST_ADAPTER.validate_python(result.get("resources"))
            hits = [self._hit(library, row) for row in rows]
            if summaries and any(hit.layer == Layer.DETAILS for hit in hits):
                raise _protocol()
            return hits[: query.limit]

    async def upload(self, library: Library, command: Document) -> Imported:
        """仅转发内存中的本地文本。等待处理回执，不重发超时请求或冒充已索引。"""
        uri = library.resolve(library.resolve(command.path) + "/" + command.filename, absolute=True)
        async with self._session(library.tenant_id, library.actor_id) as session:
            try:
                await session.result("/api/v1/fs/stat", uri=uri)
            except DomainError as error:
                if error.code != "OPENVIKING_MISSING":
                    raise
            else:
                raise _failure(409, None)
            temp = await session.send("POST", "/api/v1/resources/temp_upload", upload=command)
            identifier = _text(
                JSON_OBJECT_ADAPTER.validate_python(temp.get("result")).get("temp_file_id")
            )
            if not re.fullmatch(r"[\w-][\w.-]{0,254}", identifier) or ".." in identifier:
                raise _protocol()
            result = await session.result(
                "/api/v1/resources",
                body={"to": uri, "temp_file_id": identifier, "wait": True, "strict": True},
            )
            if result.get("root_uri") != uri:
                raise _protocol()
            if result.get("status") != "success" or result.get("errors"):
                return Imported(uri=uri, state="failed")
            queue = JSON_OBJECT_ADAPTER.validate_python(result.get("queue_status", {}))
            states = [
                JSON_OBJECT_ADAPTER.validate_python(queue.get(key, {}))
                for key in ("Semantic", "Embedding")
            ]
            if any(state.get("errors") or state.get("error_count") for state in states):
                return Imported(uri=uri, state="failed")
            done = all(
                state.get("error_count") == 0
                and type(count := state.get("processed")) is int
                and count > 0
                for state in states
            )
            return Imported(uri=uri, state="indexed" if done else "pending")

    async def remove(self, library: Library, path: str, *, whole: bool = False) -> None:
        """删除根必须走独立的整库撤权用例。只投影目标，忽略上层语义刷新地址。"""
        uri = library.resolve(path)
        if (uri == library.root) != whole:
            raise DomainError("KNOWLEDGE_PATH", "请使用独立的知识库删除操作", 403)
        async with self._session(library.tenant_id, library.actor_id) as session:
            data = await session.send(
                "DELETE", "/api/v1/fs", params={"uri": uri, "recursive": True, "wait": True}
            )
            if JSON_OBJECT_ADAPTER.validate_python(data.get("result")).get("uri") != uri:
                raise _protocol()
