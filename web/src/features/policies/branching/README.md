# 条件分支与分支汇合

本目录负责控制流草稿编辑和字段建议，不执行 ZEN 条件、不替代后端结构校验。协议预算、节点种类和控制原因由 Python schema 与枚举生成到 `api/generated/controlFlowDefaults.ts`，通过 `npm run api:generate` 更新。

- `BranchEditor` 按首次命中顺序编辑条件、名称和目标节点，默认出口始终保留。修改顺序不改 `case_id`；删除条件同时移除该出口和对应汇合条目。
- `MergeEditor` 为各出口配置独立字段映射，快捷选择限定公共祖先和当前路径；嵌套分支只暴露已闭合的汇合结果。手填路径仍由保存/检查服务拒绝非法跨路径引用。
- `draft.ts` 提供纯变更、来源范围和节点改名。`NodeIdentityEditor` 改名时保护尚未应用的字段与 JSON，并原子更新边、普通映射、路径映射和 `branch_ref`。
- `../graphAdapter.ts` 保留 `source_case` 的边身份；同端点的不同出口独立删除。`../graphCopies.ts` 适配 JDM 原生复制粘贴，生成合法新 ID 并维护内部引用，视图元数据不进入保存正文。

新建分支/汇合自动声明 `control_flow_version: 1`；历史普通图不自动升级。画布沿用 JDM 公开单 handle，通过属性区选择目标并在连线上显示出口名称，禁止无出口身份的拖线。结果证据复用 `runs/ControlFlowEvidence.tsx`，分别展示选中出口、未选中和控制不可用，不把 SKIPPED 当作执行成功。

使用方式：新增条件分支，绑定 `matched` 等输入，填写条件和每个出口目标；新增对应汇合，按路径映射统一结果字段，最后让 output 绑定汇合输出。查询必须位于需要查询的路径内，公共祖先查询仍会执行。完整普通和嵌套示例位于内置 Skill 的 `examples/branching-policy.json` 与 `examples/branching-nested-policy.json`，其中连接、名单 ID 为示意资源。

验证覆盖条件排序、默认出口、来源隔离、改名保护、复制、同端点出口往返/删除，以及模拟/运行控制证据。运行 `npm test -- src/features/policies/branching src/features/policies/graphAdapter.test.ts src/features/policies/builtinZenJdmSkill.test.ts src/features/runs/RunEvidence.test.tsx`；完整门禁和浏览器实际范围见本任务的 `research/frontend-validation.md`。
