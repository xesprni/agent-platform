# 项目预算协作审批

本例将一笔项目采购预算申请送入 6 个并行决策表，分别检查准入、项目状态、供应商、申请频次、预算和组合条件。单表按首个命中行返回，聚合优先级为 REJECT、REVIEW、PASS。所有金额以人民币分为单位，示例值只用于验证流程。申请编号用于业务关联，重试同一请求应复用请求编号。字段见 bundle.json 和 samples.json。

## 文件与使用

- `bundle.json`：平台原生策略包，内含6份可编辑JDM决策表和输入/输出Schema。
- `policy.json`：创建策略参数和在执行前确定的40个完整期望结果。
- `samples.json`：40个正常、命中、冲突与边界样例，覆盖每条业务规则。
- `invalid-samples.json`：7个输入契约错误样例。
- `run_example.py`：默认离线验证；`--install`登录本机API、创建独立草稿、执行模拟并提交固定样例检查。

在项目根目录运行：

```sh
.venv/bin/python examples/project-approval/run_example.py
.venv/bin/python examples/project-approval/run_example.py --install
```

安装只使用现有服务/API，通过选定的应用数据库（MySQL 或 SQL Server）保存策略、候选、运行及检查证据；不复制业务状态模型。脚本使用本机配置的 `AGENT_PLATFORM_BOOTSTRAP_USERNAME` 登录，从 `AGENT_PLATFORM_BOOTSTRAP_PASSWORD` 或终端隐藏输入读取密码。管理员和普通账号默认须先在管理台绑定 MFA，安装时按提示输入动态码。仅显式启用 `AGENT_PLATFORM_LOCAL_DEV_SKIP_MFA=true` 的本机开发环境可使用密码会话。凭据仅在内存使用。客户端禁用自动重试；发生错误保留已完成事实，后续运行重读校验。安装清单位于 `artifacts/project-approval-example/install.json`。只允许默认本机API，最多扫描1000条策略；重跑仅复用同一场景、相同内容的未发布草稿，内容冲突直接停止，不覆盖人工编辑。

成功后草稿仍为DRAFT，编译和固定样例门禁已通过，等待使用者查看模拟结果并按平台流程送审、批准和发布。此示例不生成审核批准或切换线上版本。真实历史回放未执行、不属于此例门禁，不应当作真实回放或收益验证。

## 验证与定位

前端格式回归使用真实的 `decisionModelSchema` 检查6份JDM：连线必须显式声明 `type: "edge"`，输入/输出节点及决策表默认字段完整。ZEN执行通过不能替代编辑器Schema通过。运行 `pnpm --dir web exec vitest run src/features/policies/editors/rulesetTemplate.test.ts` 验证可编辑契约。

离线验证使用项目真实PolicyCompiler、PolicyRunner及ZEN引擎，逐一比对完整期望输出，断言每个规则集trace成功，并统计27条业务规则覆盖；7个非法输入必须返回TYPE_MISMATCH。在线安装还通过本机API创建47条SIMULATION运行，并用40条成功运行的真实ID执行检查；错误样例保持FAILED证据。

例如，项目可用预算充足且各项正常时返回 PASS。新供应商与新团队首次合作申请 1 万元时命中组合规则，返回 REJECT。调整阈值需另建策略修订并重跑固定样例。

## 当前策略契约

策略包只使用最新特征契约 v2。名为 `features` 的节点保留稳定 ID，但类型为 aggregate：它仅计算请求携带的合成值，保持原表达式、绑定和完整期望结果，不声称拥有外部特征的单位、窗口或来源时间证据。真实来源特征应另建 DATA/Feature 并明确逐字段声明，不能把此演示作为外部时间质量验收。
