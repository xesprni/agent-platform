# 聊天页面

`/agents` 使用 `ChatListPage` 按真实本人会话分页，每行展示会话标题、Agent名称、创建时间及最近运行状态。`/agent-threads` 保持服务端租户与操作者隔离，附加元数据按同页父键批量投影。

`NewChatDialog` 分页选择可执行且已发布、已启用的Agent，创建独立会话；同次创建及响应不确定后的重试使用同一幂等键和固定输入，离页后的迟到响应不跳转。错误保留输入并允许重试。

`/agents/:id?view=conversation&thread=:threadId` 使用 `ChatConversationPage` 装配既有 `AgentChat`。精确会话编号优先于浏览器上次选择；消息、固定版本、工具中断、执行追踪和离页输入保护复用原协议。

Agent 管理目录和配置编辑页已恢复产品路由，聊天会话仍位于 `/agents`。已有Agent配置继续供聊天和Workflow执行使用，不删除配置和历史。

验证入口：`ChatListPage.test.tsx` 覆盖独立会话、精确跳转、无管理操作和幂等重试；`AppRoutes.test.tsx` 覆盖旧管理路由退场；`AgentChat.test.tsx` 保留原消息及审批行为回归。
