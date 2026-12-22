# 系统管理简化实施边界

日期：2026-10-29。用户要求直接实施，不新建Trellis任务。此前多角色/OAuth方案作为历史保留，本文件描述最新行为。

## 账户

- 人工账号仅管理员/普通账号两类，`Identity.is_admin`为当前权威字段；`AuthorizationMode.SIMPLE="simple"`。普通账号固定拥有read/edit/review/publish/execute/data.read/connections.manage，管理员在此之上拥有identity.manage、accounts.read/manage、applications.read/manage、security.read/manage/audit.read。业务自身的审核、版本与禁止自审不变。
- 旧服务身份的legacy/roles权限保持独立，绝不能取得人工管理员权限。历史角色、绑定与委派表保留，人工当前权限不再读取这些表。移除角色管理公开路由及页面；旧的账号角色分配入口关闭。
- 创建账号请求使用`is_admin: bool=false`；`UpdateAccount`保留显示名及expected_revision，新增可选`is_admin`。账号投影增加`is_admin`，历史roles可保留只读兼容字段但页面不使用。只列人工账号。
- 管理员类型变化锁租户安全锚点、校验 CAS 及当前管理员会话，禁止改变自己的类型，保护最后有效管理员；改变类型撤销旧认证状态。固定1小时access、登录起48小时会话、所有人工账号默认登录验证 MFA，仅显式本机开发模式允许免验。管理员修改本人密码时必须同时验证当前密码和 MFA，恢复流程仍由本人完成。
- 迁移根据旧权威权限来源识别管理员，legacy含identity.manage/accounts.manage/security.manage，或roles模式当前启用同租户人工角色含这些能力；不能把已撤销角色或旧JSON合并回来。其余人工账号统一普通账号；切换时提升credential_epoch。

## 应用凭证和接口

- 凭证直接`Authorization: Bearer <credential>`，绑定一个应用，无OAuth换票/外部JWT/用户可配期限。新凭证`expires_at=null`，保留hash-only与一次展示，禁用立即拒绝后续调用。
- `ApplicationCredential`新增可空`legacy_expires_at`保存切换前的截止历史，`expires_at`改可空；迁移在清空当前截止前禁用原本已到期的凭证及对应ApiKey，不恢复过期/撤销/禁用凭证。
- 首期仅`POST /rpc-api/riskcenter/policies/{policy_id}/evaluations`、`GET /rpc-api/riskcenter/evaluations`、`GET /rpc-api/riskcenter/evaluations/{run_id}`。关闭`/oauth/token`及旧`/open/v1`路径；凭证不能认证`/admin/riskcenter`后台、MCP/Agent或人工会话。
- 移除应用scope、逐策略/字段授权、预算和轮换宽限的管理入口及页面；平台仍按内部默认值控制速率、并发、正文、结果与deadline。新调用可执行同租户已发布策略，只读取本应用正式运行。
- 新接受运行在既有`RunAccessContext.fixed_projection`内使用明确的简化业务结果模式，记录仍与Run同事务；只返回业务result，禁止输入、trace、bundle及原始证据，大小受接受/当前较小预算约束。既有运行继续遵守原接受字段上限，不能因切换鉴权扩大旧结果。
- Worker复核当前应用/服务身份/策略与接受快照，池等待后的发送前复验保留；普通凭证禁用阻止新请求，已发副作用不声称回滚。
- 应用资料及凭证管理只给管理员。页面保留简明应用名称/说明和凭证列表、颁发、禁用及一次秘密展示；不展示scope、资源授权、预算、到期或宽限配置。

## 审计与集成

- 审计去掉证据列；动作代码在协议/历史中保留，页面与筛选使用同一中文映射，未知动作采用受控中文兜底。
- 主流程统一维护当前ORM结构、API装配、生成契约、单库SQL交付/manifest与规范文档；不保留历史迁移。前端实现者不手改生成文件。
- 验证管理员/普通账号边界、自授与最后管理员竞态、服务身份隔离、长期凭证禁用与应用/租户隔离、旧前缀关闭、历史截止及接受上限、界面去角色/去复杂授权/中文动作和已修复筛选间距。
- 先用独立QA做迁移与回归，最后备份并更新当前5173专用预览库；原13306旧库不转换、不清空数据。运行日志/PID/缓存和所有私密配置均不提交。

已实施并完成隔离QA、SQL安装及5173预览复验，实际结果见[验证记录](../validation/system-management-simplification.md)。应用两章采用独立草稿/提交生命周期，临时凭证表单使用本地清空；不再用未提交输入互相锁定章节。
