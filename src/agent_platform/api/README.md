# HTTP API入口

本目录按业务模块组织FastAPI路由，应用工厂为
`agent_platform.api.app:create_app`。依赖从dependencies注入可信Actor、每请求
Session及进程Runtime；业务校验和事务仍由modules中的应用服务负责。

auth/audit/policies/connections/runs/agents/model_connections/mcp_connections/
skills/schedules/history分别注册一次，健康检查独立。公共分页声明在
common/pagination，响应schema显式投影；HTTP与MCP共用的只读领域投影在
modules相应read_models，业务模块不能反向导入本目录的router或app。

组件状态页通过 `GET /admin/riskcenter/system/components` 检查当前副本、数据库、Broker 和 SDK 结构。已有管理员可用 `POST /admin/riskcenter/system/components/agent-persistence/initialize` 单独补齐缺失的 Agent 存储。权限分别为 `security.read` 和部署所属租户的 `security.manage`；写操作记录审计，SDK 迁移和状态核验使用同一应用库。

API生命周期关闭Runtime和数据库池；SSE保留身份、Last-Event-ID、有界读取
和取消释放，不转成缓冲JSON。异常响应不包含Pydantic原始input、凭据或SDK
异常正文，请求关联由middleware/request_logging管理。

本地启动示例（不是生产部署配置）：

```sh
uv run uvicorn agent_platform.api.app:create_app --factory --host 127.0.0.1 --port 8080 --no-access-log
```

离线契约由web/scripts/export_openapi.py导出，不启动lifespan或连接服务。
目录归并基线完整OpenAPI保持99路径、118方法逐项相等；后续有意协议变化
应单独生成并检查，不能只比较路由数量。验证使用request_logging单元测试、
既有HTTP鉴权/租户集成测试及前端api:check。

Agent输入仅接受明确结构4/提示词2，协议迁移字段已移除；业务修订历史仍独立保留。
目录元数据和历史原文不走执行加载器，旧对象不能因读取失败拖垮整页，也不能隐式
进入新图。可信terminate只封存已证明停止的运行事实，不需要解释旧配置。

`pnpm --dir web api:generate`同时生成OpenAPI类型和agentDefaults.ts；后者由
Python AgentConfig类型化工厂导出，前端defaultConfig经Zod校验克隆，避免两端调用
额度、并发、提示词缺省值不同。`api:check`对三份生成产物共同检查漂移。
