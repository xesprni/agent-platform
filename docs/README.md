# Agent Platform 文档

| 目标 | 入口 |
| --- | --- |
| 启动管理台、配置密钥、检查构建 | [仓库快速启动](../README.md) · [环境示例](../env.example) |
| 了解运行角色、持久化与故障恢复 | [部署指南](deployment-guide.md) · [双引擎自动初始化](../sql/README.md) · [数据模型](database-design.md) |
| 管理员排查和升级 | [调试偏好、文件日志、发布签名、宿主执行器与回退边界](system-updates.md) |
| 部署知识库、配置租户与迁移旧问答 | [OpenViking 知识库](knowledge-openviking.md) |
| 接入模型与官方账号 | [Agent CLI 接入、隔离和更新](agent-cli.md) |
| 使用角色、任务确认、伙伴协作与外部接入 | [助手团队与 A2A](a2a-bots.md) |
| 从示例开始编排 | [项目审批](../examples/project-approval/README.md) · [Agent 维护策略](agent-policy-maintenance.md) · [业务 ID 接口](policy-business-id-api.md) |
| 开发和评审 | [项目架构](project-architecture.md) · [初期方案](platform-overview.md) · [前端设计](../DESIGN.md) · [管理台开发](../web/README.md) |

管理接口以 `/admin/platform` 开头，应用接口以 `/rpc-api/platform` 开头。最新 HTTP 契约见 [OpenAPI 快照](../web/openapi.json)。初期方案保留设计背景，部署选项和接口以当前实现与上述指南为准。
