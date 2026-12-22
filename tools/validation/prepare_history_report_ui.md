# 默认租户历史报告界面验收夹具

`prepare_history_report_ui.py` 仅用于本机合成数据的浏览器验收。它通过正式服务生成可追溯报告，不直接插入 Run、工具回执或统计正文，也不模拟业务标签。统计正确性、安全边界与迁移验证仍见任务的 `history-report-backend-batch-four.md` 和专项测试。

## 使用边界与依赖

- 固定数据库 `mysql+asyncmy`、`127.0.0.1:13306`，拒绝其他主机、端口及 URL 查询参数。沿项目 Settings 从既有环境加载连接配置，不打印凭据。
- 只读复用默认租户既有 human/bootstrap Actor `24fee277-c6b7-436e-9a9d-22bf3cc3ddd6`。检查当前权限并记录摘要；缺权限直接失败，不创建身份、不扩权、不恢复或覆盖身份。
- 需要项目 `.venv`、测试依赖、已完成迁移的本机 MySQL，以及正式 MySQL Saver/Store 依赖。模型元数据指向 `http://127.0.0.1:9/v1`，只保存无业务作用的合成占位 key；执行必须通过显式 `model_override`。
- 有限模型直接复用 `tests/integration/test_agent_history_chain.py::HistoryChainModel`，最小 ZEN 图复用 `test_core.bundle`。只导入模块，不运行 pytest fixture。真实 AgentWorker、DeepAgents、MySQL Saver 和四个工具服务正常执行；只有模型推理被有限脚本替换，没有商业模型或外部数据源调用。
- 所有平台业务读写经 ORM 和正式服务。读取工具回执有上限；清理候选运行最多100条并拒绝异常超限。夹具仅创建一个私有 Agent、一个占位模型、一个合成策略及两个真实候选。

## 命令

在仓库根目录使用现有本机配置运行：

```bash
.venv/bin/python tools/validation/prepare_history_report_ui.py prepare
.venv/bin/python tools/validation/prepare_history_report_ui.py verify
# 浏览器验收完成后执行：
.venv/bin/python tools/validation/prepare_history_report_ui.py cleanup
```

`prepare` 顺序调用 RuleService 创建策略和两个候选，SimulationService 对真实基线候选执行，然后由 Profile/Thread/Run 服务接受 Agent 运行。脚本模型从 `history.list` 发现未知源 ID，依次调用 `history.trace → history.replay → history.report`，目标候选携带真实 ID/revision/digest。Worker 最长90秒，结束后检查五轮模型调用、四个工具回执、写入者已停止，以及源模拟/父 Agent/回放三条成功终态。

清单固定为 `artifacts/platform-completion/history-report-ui-fixture.json`，每个服务提交后原子更新。正常结束停用新占位模型，保持私有 Profile 启用以便正常登录读取报告。重复 prepare 只复核已有 prepared 清单，不重复创建。verify 读取真实不可变报告，检查统计和摘要，并确认 Actor 权限摘要未变化。

cleanup 经正式取消接口处理仅归属清单策略/Profile的非终态运行，再停用仅自建模型/Profile，保留候选、运行、checkpoint、报告与审计。先核验精确名称、租户及 Profile 所有者；不会删除历史证据。Profile 停用后报告读取按产品实时授权拒绝，因此必须在浏览器验收后执行。cleanup 可重复执行；清单变为 cleaned 后再次 prepare 会拒绝覆盖。如需新一轮验收，先保留并人工归档旧清单，再运行 prepare。

普通异常会标记 failed 并尝试取消本夹具运行、停用占位模型；若进程被强杀，应保留清单并检查真实 writer/recovery 状态，不能把本地超时当成写入者死亡证据。清理被正式服务拒绝时按原错误处理，不通过直接 ORM 写状态绕过。

## 本次实际执行证据

2026-10-26 已实际执行 prepare，默认租户生成 `本机报告验收 65462cd22a65`：

- 报告：`667962d3-13e7-48fb-b5c7-7efb3de7ab0d`，普通页面 `/history/reports/667962d3-13e7-48fb-b5c7-7efb3de7ab0d`。
- 父 Agent Run：`3f224cd7-bf53-42e3-a11d-3037d9d84f28`；Profile：`714c3c5d-a4ea-4eab-8b61-779d542890e6`。
- 源与候选对照由真实 ZEN 得到 `score=1 → score=2`；1个样本、1个结果变化，无真实标签。详细 ID/摘要/终态见清单。
- 三条 Run 均 SUCCEEDED；model_calls=5、tool_calls=4、writer_stopped=true。没有遗留 QUEUED/RUNNING 夹具任务；占位模型已停用，Profile 保持启用。
- 该脚本 Ruff/format/mypy 通过。未因此重启服务、运行全套测试或修改冻结产品源码。cleanup 留给主流程浏览器验收后执行，不能宣称本次已执行 cleanup。
