# 响应调用链

此模块只负责聊天执行证据的投影与展示。`AgentEventTimeline` 保留连续正文和持久回复去重，调用 `projectCallChain(events)`，再把结果传给 `AgentCallChain`。例如 `<AgentCallChain chain={projectCallChain(events)} />` 可独立展示已有事件，不会创建网络请求或工具调用。

输入沿用 `useAgentEvents` 的当前运行事件列表及顺序，最多保留 500 项。正文通过独立的 `AgentReplyProjection` 累计，不因该事件窗口裁剪而丢失开头；调用链不消费或伪造正文投影。投影以模型 `call_index` 和工具 `tool_call_id` 配对；重名或缺少身份不能互相补全。每个事件与未结束步骤最多处理一次，时间和空间复杂度均为 O(n)。原始事件引用保留，默认最近三项优先展示模型、工具与重试；完整链、事件目录和单条原文逐层按需挂载。

新一轮开始后，上一轮的“查看本轮执行记录”保留在对应消息下方。展开后 `AgentTurnRecord` 从历史事件接口读取一页，使用相同的步骤投影。分页时以“本页调用步骤”标明范围，也可分别查看本页原始事件。已有最终答复的轮次仍可在此处展开“查看本轮过程输出”，分段阅读此前记录的公开文字。历史详情的重试和翻页均为只读请求。

服务端 `elapsed_seconds` 或身份匹配、顺序正确的起止时间才提供耗时；缺失、非法和倒置时间显示未知。`tool.completed` 只表示“已返回”，不推断业务成功。运行终态或人工等待会把缺少结束事件的调用显示为结果未知；恢复后不跨等待边界猜测配对。未知类型只显示有界类型摘要，原载荷仍可核验，不提取或请求模型内部推理。

组件依赖共享 Disclosure、JsonDetails、Tooltip、安全 Markdown 与现有设计 token；独立样式位于 `agent-call-chain.css`。没有自身副作用或重试路径；权威失败、取消、批准与恢复操作仍由父级会话服务负责。`runId` 变化会重置阅读层展开状态，正文按现有 `run_id` 和旧消息 completed 全文规则去重。

验证命令：`pnpm --dir web test src/features/agents/callChain.test.ts src/features/agents/AgentEventTimeline.test.tsx`。投影测试覆盖重试、失败、等待、同名不同 ID、缺失时间、未知事件和未结束调用；组件测试覆盖正文去重、按需证据与切运行重置。真实 SDK 与不同视口截图由父任务另行核验，单测不代表真实运行验收。

### 前端订阅与刷新

每次运行订阅独立持有原始事件和非正文增量事件两个窗口，各保留最近 500 项。相同事件对象共享引用，切运行、显式重连或卸载释放。正常首包、状态和完成帧按包提交，连续正文按 50ms 窗口更新。AgentChat 通过 AgentReplySource 将正文订阅限定到回复组件，非增量事件或进入接收阶段时才更新父级。独立使用 useAgentEvents 仍会获得原始窗口。Markdown 流式分段仅用于可独立解析的普通段落，容器语法和最终正文整体解析。

断线或缺少终态的 EOF 按 1.5、3、6、12、30 秒退避，加入 ±20% 抖动且不超过 30 秒。每次订阅最多自动重试 10 次，仅打开连接不重置额度，耗尽后可手动重新连接。后台暂停重连计时，回前台立即恢复待重连项。历史运行已确认终态时正常 EOF 即结束。HTTP 400、401、403、404、410、422 不自动重试。回归见 agentStreamPerformance.test.tsx 和 StreamingMarkdown.test.tsx。
