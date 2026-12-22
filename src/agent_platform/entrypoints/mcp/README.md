# 对外 MCP 规则工具

这里是基于官方 MCP Python SDK `FastMCP` 的 Streamable HTTP 适配，职责仅限认证、输入、协议与入口范围。规则状态与 MySQL 事务全部复用 `RuleService`，模拟复用 `SimulationService` 与正式 Runner。它与项目内 Agent 调用外部 MCP 服务是不同方向的能力。

## 启用与生命周期

默认关闭。独立入口通过 `AGENT_PLATFORM_MCP_ENABLED=true`、`AGENT_PLATFORM_MCP_PUBLIC_URL` 启用，后者必须包含 `/mcp` 路径；未配置时启动明确失败。示意本机命令：

```sh
AGENT_PLATFORM_MCP_ENABLED=true AGENT_PLATFORM_MCP_PUBLIC_URL=http://127.0.0.1:8001/mcp \
  .venv/bin/uvicorn agent_platform.entrypoints.mcp.server:create_app --factory --host 127.0.0.1 --port 8001 --no-access-log
```

命令关闭 Uvicorn 默认原始 URL 访问日志。嵌入其他 ASGI 宿主或使用反向代理时，同样单独关闭或脱敏这些访问日志；MCP 认证和业务审计不替代宿主日志配置。

平台数据库和秘密配置仍来自主 `Settings`。生产公开地址使用 HTTPS，并使反向代理保留正确 Host。DNS 重绑定保护只允许配置的 public_url 主机和端口。`AGENT_PLATFORM_MCP_REQUEST_MAX_BYTES` 默认 1 MiB；结果另受平台 payload_max_bytes 限制。

宿主内装配时构造 `RuleMCPServer(database, settings, config, runner)`，挂载其 `app`，并在宿主 lifespan 中显式进入 `async with endpoint.lifespan()`。ASGI Mount 不自动运行子应用 lifespan；不得同时重复启动同一 session manager。宿主拥有数据库与 Runtime，关闭 MCP 会话后再关闭池。独立工厂已经处理该顺序。

## 身份与范围

客户端发送 `Authorization: Bearer <平台 JWT 或 API key>`。使用 `IdentityService` 校验，不能由客户端工具参数指定 tenant、actor 或 permissions。入口要求 read，工具额外要求 edit、execute 或 publish；每次请求与调用重新读取身份，已有连接也不能继续使用撤销的权限。SDK 元数据不表示此入口实现 OAuth 登录/动态注册；客户端应使用平台现有签发流程获取 token。

可设置 `AGENT_PLATFORM_MCP_ALLOWED_POLICY_IDS='["策略ID"]'` 进一步限制策略。未设置表示此身份所属租户内策略；空数组表示不开放任何策略。范围限制和服务租户检查同时执行。

## 工具参数

工具均返回结构化 JSON，schema 可由 MCP `tools/list` 获取。工具命名与 Agent 能力一致，参数使用具名 command：

| 工具 | 参数 | 额外能力 |
| --- | --- | --- |
| `rules.list` | offset=0、limit=30（最多100） | read |
| `rules.get` | policy_id、可选 change_id | read |
| `rules.create_draft` | policy_id、command={bundle, base_version} | edit |
| `rules.save_draft` | change_id、command={expected_revision, bundle} | edit |
| `rules.check` | change_id、command={expected_revision, fixed_sample_runs?, replay_run_ids?} | edit；引用证据还需 data.read |
| `rules.diff` | change_id | read |
| `rules.simulate` | change_id、command={expected_revision, business_id, inputs} | execute + data.read |
| `rules.submit_review` | change_id、command={expected_revision} | edit |
| `rules.publish` | change_id、command={idempotency_key} | publish |

没有 approve 工具，也不能通过工具绕过人工审核。publish 要求已有精确 revision/内容摘要的真实批准和发布 CAS；重试必须复用 idempotency_key。创建草稿与模拟都是新操作，网络结果不确定时应先查询确认，不应盲目重试；保存等操作通过 revision 防止重放覆盖。

无 token/已撤销 token 在 HTTP 层返回401；缺少基础 read 返回403。工具内范围、审核、CAS 和输入错误通过 MCP `isError` 返回安全的领域错误文本，不暴露内部异常或凭据。示意调用：

```python
await client.call_tool(
    "rules.check",
    {
        "change_id": "服务端返回的候选ID",
        "command": {"expected_revision": 1},
    },
)
```

验证命令为 `.venv/bin/pytest tests/integration/test_external_adapters.py -q`。真实 SDK ClientSession 经本机 Uvicorn HTTP 完成 initialize、tools/list、创建/检查/模拟，覆盖未批准发布拒绝、入口范围、实时降权和撤权，不用 mock 替代协议验收。
