# 共享任务浮层

`ModalSurface` 通过共享栈管理 Portal、焦点、Escape、背景 inert/aria-hidden 与 body 滚动锁。最上层接管键盘，子层关闭恢复下层触发器，末层关闭恢复页面触发器和已有背景属性。嵌层先后挂载、下层先卸载及 StrictMode 都使用同一生命周期；浮层内的动作菜单、自绘 Select 和焦点所属 Tooltip 先自行处理 Escape。Select 的 Tab 先恢复触发器，再继续父层表单顺序及首尾循环；悬停在其它内容上的 Tooltip 不抢占当前控件的 Escape。

用户关闭共享弹窗或抽屉时，当次提交即释放模态栈，退出面停止接收键盘和指针。遮罩淡出，面板沿入场方向返回。浏览器完成 CSS 过渡后清理退出内容；减少动态或缺少过渡时立即清理。普通任务快速重开会创建新会话，常驻抽屉保留原实例。

若业务组件随选中项或开关整体卸载，应将条件放在 `OverlayPresence` 内，让该边界持有退场期间的原任务。权限判断与身份、对象的强制卸载放在边界外，工作视图停用仍由 `OverlayActivityScope` 同步处理。直接使用受控 `open` 的共享组件已内置此边界。

`Drawer` 保留原导航参数，默认 `size="small"`；对象辅助任务可选 `medium` 或 `large`。`FormDialog` 用于短表单，支持相同的 `description/footer/dirty/pending/contextKey`，可通过 `cancelLabel` 将已取得回执后的“取消”改为“关闭”。字段、权限、业务请求、异步防重和提交后的权威刷新归调用方，浮层不访问 API。

`Drawer.keepMounted`默认false；显式开启时，关闭仅停用同一Portal与子表单，不重新创建草稿或请求Hook。关闭状态不注册模态栈、焦点陷阱、背景隔离或滚动锁，嵌套ModalSurface同步停用；重新打开恢复同一实例。保留实例不代表提交或丢弃，确认放弃后的业务重置仍归调用方，身份/对象变化用contextKey明确作废。

对于保留挂载但通过hidden切换的工作视图，使用`OverlayActivityScope active={visible}`显式传递UI活动性；其下浮层退出可见层和模态栈，返回时恢复原草稿。该Scope不卸载聊天、不关闭SSE、不改变权限或运行状态；禁止依赖DOM祖先扫描猜测可见性。共享ModalSurface消费同一活动性，非模态Select/Tooltip/ActionMenu也须按相同Scope隐藏各自Portal与监听器。

```tsx
<FormDialog
  open={open}
  title="创建 Agent"
  description="先创建草稿，再配置完整依赖。"
  dirty={name !== "" || rawJsonDirty}
  pending={pending}
  contextKey={`${identityKey}:new-agent`}
  onClose={() => setOpen(false)}
  footer={
    <Button loading={pending} onClick={submit}>
      创建草稿
    </Button>
  }
>
  {/* 业务字段由所属功能模块装配。 */}
</FormDialog>
```

提供 `footer` 时，容器自动在业务动作前添加受保护的“取消”按钮，不需再传直接关闭按钮。标题关闭、取消、Escape 和遮罩统一通过本地放弃确认；“继续编辑”保留输入，“放弃修改并关闭”只调用关闭回调。`pending` 禁止用户关闭，调用方仍应禁用自己的表单和提交按钮。默认在退场结束后卸载，keepMounted 场景停用并保留实例。权限或身份变化时作废上下文。不将关闭视为撤销服务端请求。

`contextKey` 必须包含身份、对象和相关修订；变化时重挂载整个局部会话，清理旧关闭确认及子组件局部状态，不调用新对象的 `onClose`。旧异步业务完成仍须由功能 Hook 核对身份和选择世代。只有确认对象未变时才允许更新，不依赖浮层处理业务回调。

本地关闭保护不注册路由 blocker。路由页只挂一个 `UnsavedChangesGuard`，合并表单、辅助层和 `JsonEditor.onDirtyChange` 的全部 dirty 来源。JSON 等价 value 不重置文本，真正的权威值在原始文本干净时同步；存在未应用文本时保稿，通过“使用最新配置”及站内放弃确认重置，取消保留本地文本。跨对象使用 React key 重建编辑器。

验证入口：`ModalSurface.test.tsx`、`ProtectedForms.test.tsx`、`ConfirmationDialog.test.tsx`、`UnsavedChangesGuard.test.tsx` 与 `../json.test.tsx`。这些 jsdom 交互测试验证客户端契约，实际浏览器的响应式与原生 inert 行为须另行验收。
