# 知识库

新管理台和 Agent 使用 [OpenViking 知识空间](../../../../docs/knowledge-openviking.md)。空间用例入口为 `spaces.SpaceService`，内容仓库契约和路径边界见 `resources.py`。下文描述为保留既有 Workflow 引用和审计而维护的旧版问答接口。

## 历史客服问答

知识库是租户管理的问答资源。管理台负责维护标准问题、答复原文、其他问法、来源说明和启用状态。Workflow 引用知识库 ID 和固定修订，从本节点输入取得一段问题文本。

管理接口位于 `/admin/platform/knowledge-bases`。目录和问答读取要求 `READ` 权限，修改要求 `CONNECTION_MANAGE`。每次修改在同一 MySQL 事务中锁定资源、保存不可变修订并记录审计。知识库沿用 `agent_asset` 和 `agent_asset_revision` 表，资源类型为 `knowledge`。每个知识库的完整修订正文上限为 1 MiB。条目编辑使用条目自身的修订号进行并发检查。

检索把问题规范化后，与标准问题和其他问法作完整匹配。单条命中时返回答复原文及引用，其中包含知识库和条目的 ID、修订、标题和来源。没有匹配或多条匹配时返回空答案和对应原因。执行前同时检查固定修订与当前资源状态。已撤下的条目即使出现在旧修订中，也不能生成新答复。已发出的引用仍可通过指定知识库修订查询原文。

例如，向 `/{id}/search` 提交 `{"query":"如何查询订单状态？","revision":2}`。在返回的引用中取出条目 ID，访问 `/{id}/articles/{article_id}?revision=2` 即可核对原文。知识库或修订不存在会返回 404，停用资源和并发修订冲突会返回 409。

运行 `.venv/bin/pytest -m integration tests/integration/test_knowledge_resource.py`，使用本地 MySQL 隔离租户检查修订引用、并发、撤回和权限。
