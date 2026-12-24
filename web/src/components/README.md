# 共享交互组件

本目录只管理展示、可访问性和短期交互状态。API 请求、身份、权限、版本 CAS 及业务事实由功能模块拥有。`ui.tsx` 是业务兼容导出入口；`ui/` 保存 shadcn 源组件，采用 `web/components.json` 的 new-york / neutral / CSS variables 配置，`lib/utils.ts` 的 `cn` 组合类名。`ui.css` 由应用样式入口统一加载，消费全局 token，不重新定义主题；`styles/shadcn.css` 只加载 theme/utilities，不启用会重置成熟画布的 preflight。

`PolicyFilter.tsx` 是目录共用的业务选择器，不属于基础 UI：有界读取策略名称与精确编号，调用方控制筛选值、权限和 URL。消息、投递与模拟目录复用同一入口；`emptyMessage` 可表达各目录的空状态。

## 调试与展示

DebugModeProvider 默认关闭，只持久化浏览器偏好。业务页用 DiagnosticText 显示错误，TraceId 提供复制，Reference 缩短内部 UUID，DebugOnly 包裹纯诊断内容。切换不能清空草稿、修改请求参数或提升权限。JsonDetails 默认仅限调试，展示必要业务输出时传入 business 保留结构视图。JsonEditor 仍用于主动编辑配置。服务端权限、日志脱敏和安全边界见[系统维护指南](../../../docs/system-updates.md)。

## 文件边界

- `ui/`：本地 shadcn Button/Card/Tabs/Collapsible 源组件；Button 门面完成业务 variant 与 size 映射，Tabs 与 Disclosure 保留既有键盘/挂载契约。新增源组件必须接入门面及实际调用方，不能只生成未使用文件。
- `Button.tsx`：主动作、次动作、轻量动作和危险动作；图标来自 Lucide，图标按钮必须传可访问名称。默认 `type="button"`，提交表单须显式传 `type="submit"`。
- `controls.tsx`：`Input/Textarea/Checkbox` 保留原生事件、ref、表单与 aria 属性；受控数据来自功能模块。`Input/Textarea` 阻止原生校验气泡，用中文错误和 aria 描述关联呈现约束，复合控件的customValidity沿用同一反馈位置；浏览器约束仍会阻止无效表单提交。同次校验等待隐藏参数展开后聚焦首个无效字段，父级修改 value 或约束时同步已有反馈；父级拒绝受控更新时不误清错误。时间范围使用共享DateTimeRangePicker，单点可用DateTimePicker；不传 `date/time/datetime-local` 打开原生选择器。
- `ChoiceRow.tsx`：checkbox、标签/说明列及独立尾部。保留原生 checkbox 属性及 ref，说明和错误通过 aria-describedby 关联；尾部按钮不嵌在 label 中，不会意外切换选择。手机标签保留 44px 触达区域，长标签仍与控制位首行对齐。
- `Toggle.tsx`：受控 `Toggle/Switch`，`checked/onCheckedChange/label` 表达状态与意图；同一事件轮次合并重复/重入意图，pending 禁用后续连点，不发 HTTP、不改变业务事实。目录可用 hideLabel 隐藏重复对象标签，读屏名称及可见启停文字仍保留。
- `RowActions.tsx`：行内主动作与更多菜单的末端对齐组，无 toolbar 的换行和底边距；表格操作列的表头与单元格同时使用 `row-actions-column`，以相同末端内边距保持对齐。
- `Select.tsx`：受控自绘单选，兼容现有 option 声明，也接受类型明确的 options；不挂载原生 select。搜索、键盘、required 错误和 fieldset 禁用都由组件处理；不代管业务加载或请求。
- `Tooltip.tsx`：悬停/键盘焦点短暂停留后显示提示，portal 位于最近对话框内。焦点所属提示优先消费 Escape；悬停的非聚焦内容不会抢占其它控件的 Escape。`IconButton` 和兼容的 `Button.title` 使用此组件，不输出原生 title。
- `EllipsisText.tsx` 在悬停、聚焦和点击时核验实际截断。共享的 Tab 监听只沿当前方向检查到下一个可聚焦控件或首个截断项，按需提供临时停靠点，失焦后清除。Tab 和 Shift+Tab 都使用原生焦点移动，模态首尾循环沿用既有模态栈。组件卸载后释放最后一个共享监听，不为每格监听尺寸。
- `HelpTip.tsx`：复杂参数的小型灰色帮助入口，Props 为 `label/children`，通过 Tooltip 支持悬停、焦点、点击、外点及 Escape；必填说明、错误和真实副作用不能只藏在帮助里。
- `Toast.tsx`：`ToastProvider/useToast`提供success/error/info反馈；成功默认3秒，错误持久且可重试/关闭。字段错误仍inline，未知防重与人工等待保留业务状态。
- `Disclosure.tsx`：高级参数渐进展示，Props 为 `title/description?/children/defaultOpen?/keepMounted?`。`keepMounted` 默认 true，收起仅通过 hidden 隐藏，始终保留字段挂载与草稿；隐藏字段触发浏览器约束失败时自动展开，配合 Input 的站内错误反馈。仅昂贵只读证据使用 `keepMounted=false`，展开才挂载，收起释放内容。
- `MarkdownPreview.tsx`：使用固定版本 react-markdown 与 remark-gfm 支持标题、列表、任务、表格、代码及链接。原始 HTML 不进入 DOM；图片仅显示说明，不自动发出远程请求；危险链接不可点击，显式外链使用 noopener/noreferrer。
- `layout.tsx`：页面标题、扁平分区、工具条、真实字段摘要。Panel 不增加业务状态。
- `TaskPage.tsx`：二级任务页统一返回、标题、说明、内容、辅助动作与页脚，使用独立 `task-page.css`；不发请求、不代管 dirty。调用方组合 `UnsavedChangesGuard` 和业务表单。
- `WorkspaceFrame.tsx`：显式选择的全宽工作区，header/navigation/toolbar/footer 与主内容分开；`SectionedTask` 要求传入 navigation。选择、首次访问和保留挂载由业务拥有，布局不卸载草稿。
- `ActionMenu.tsx`：低频操作的具名菜单，使用独立 `action-menu.css`；权限由调用方筛选或禁用，危险标记只表达动作层级，实际确认仍使用 `ConfirmationDialog`。
- `status.tsx`：统一中文语义和颜色；未知协议状态原值保留为中性色。成功、失败、等待同时使用图标和文字，不能只靠颜色识别。
- `feedback.tsx`：持久错误/成功反馈、空态、加载占位；只在明确无数据时呈现空态。
- `Field.tsx`：单控件的显式 label/id 和说明关联；`help` 在标签旁提供 HelpTip，`hint/error` 仍为常驻信息。复合字段应由业务组件提供 fieldset/legend。
- `data.tsx`：分页、可局部滚动的原生 table 外壳与手动激活页签；不复制服务端分页/筛选模型。
- `json.tsx` / `JsonTree.tsx`：JSON 编辑、代码和有界结构证据。JsonDetails 仅展开时序列化并挂载内容；JsonEditor 必须显式应用，不因每次输入修改业务草稿。
- `overlay/`：ConfirmationDialog、Drawer 和共享的 Portal/焦点生命周期。Drawer可显式keepMounted保留草稿；OverlayActivityScope只停用隐藏工作视图的子Portal，不卸载业务或中断SSE，关闭面不持有背景锁/焦点陷阱。具体实例、contextKey与嵌套保护契约见 [浮层说明](overlay/README.md)。

## 紧凑控件与输入

从 `components/ui` 导入所有业务控件。Button 使用 `size`，Input/Textarea/Select 使用 `controlSize`，取值均为 `small/medium/large`，默认 small；桌面分别为 28/32/36px，菜单与选项默认最小 34px，移动端和粗指针至少 44px。任务正文使用完整工作区宽度，阅读段落可局部限制行宽；字段可用 `form-grid` 双列并在窄屏转单列。DataTable 的 `density` 默认 compact，宽表只在局部容器滚动。

输入框聚焦由 `styles/input-focus.css` 统一在原有边框内绘制随主题调整的流动渐变，使用 `--focus-start/--focus-end` 与 `--input-focus-duration`，不增加外环、阴影或控件尺寸。覆盖 Input、Textarea、Select 触发器、搜索区既有底边、代码编辑器与消息输入外壳；复合输入仅外壳绘制焦点，内部工具按钮不触发外壳动画。失焦或禁用停止动画，错误保持红色边框与错误文字，减少动态效果使用静态渐变；高对比模式保留系统 Highlight 轮廓。普通按钮继续使用静态 `--focus-gradient`，按钮、链接、复选框和开关保留原有键盘焦点。

`base.css` 的 `sr-only` 用于 caption、legend 等非交互说明，保持读屏可用而不占视觉空间。不得将可交互控件永久藏入该类；需要键盘跳转的隐藏入口使用 `sr-only-focusable`，聚焦后恢复正常显示。

```tsx
// 示意：业务保存仍使用自己的受控状态，onChange 不推断后端接受。
<Field label="连接" hint="选择已授权连接">
  <Select
    value={connectionId}
    onChange={(event) => setConnectionId(event.target.value)}
  >
    <option value="">请选择</option>
    <option value="connection-a">连接甲</option>
  </Select>
</Field>
```

`Select.value` 为 string/number，事件为具名 `SelectChangeEvent`，`target/currentTarget.value` 均为 string，包含可选 name；保留未出现在当前选项中的旧 value，不会自动采用首项。`options` 与 children 二选一；选项为 `{value, label, disabled?, keywords?, group?}`，optgroup 也会保留可见组名、读屏分组语义和组禁用。searchable 会过滤 label、value 和别名 keywords。方向键/Home/End移动、Enter选择、Escape取消、Tab返回表单顺序；禁用选项跳过。列表通过 portal 避免表格裁切，但仍处于最近 dialog 的焦点边界；父 fieldset 提交禁用后会关闭列表并拒绝迟到选择。required 使用不可见的约束字段阻止提交，并关联自绘错误，不弹出浏览器气泡。

`Select.popupWidth` 为 `compact/wide/trigger`，普通选项默认 compact（160—240px），searchable 默认 wide（240—320px），trigger 使用触发器宽度。ActionMenu 默认 176px；两者最终宽度都受活动工作区/对话框与视口边界约束，不得为窄菜单溢出导航或屏幕。

`ChoiceRow({label, description?, error?, trailing?, ...checkboxProps})` 用于复合选择项；短筛选可直接使用 `Checkbox.label`。`Field` 继续负责文本类输入，不自动替换业务语义。`Toggle({checked, onCheckedChange, label, description?, error?, pending?, disabled?, stateLabel?, hideLabel?})` 只提出下一状态；表单应说明“保存后生效”，目录则等待原业务确认、接口回执与权威重读。未知结果、防止重复写入和原因/CAS 规则不能交给共享开关推断。

`JsonView({value})` 默认显示结构视图，对象与数组均可逐层展开/折叠，使用普通可聚焦按钮的 Enter/空格操作，并提供整体展开/收起及原文切换。结构树默认根展开、首层分支收起，最多 600 可见节点和 32 层；超过 100000 字符使用完整原文，达到节点/深度预算显示截断提示。树和复制源自同一序列化结果，复制不受折叠或预算裁剪影响。

`JsonEditor` 保留 textarea 和整体展开/收起按钮；收起使用 hidden 保留实例、输入与 dirty，应用动作会展开以定位错误。它只在显式应用时调用业务回调。`onApply` 返回 false 或抛错时显示反馈并保留原始文本和 dirty；void/true 才代表已应用。格式化只修改原始文本，不调用 onApply；恢复已应用文本时解除原始来源 dirty。复制调用 Clipboard API，失败提示手动复制；代码只以 React 文本高亮，绝不注入 HTML。JSON 高亮一次消费未闭合字符串；超过 100000 字符或 2000 个 token 时使用完整原文，避免扫描和大量 DOM 节点阻塞阅读，复制始终保留全文。`JsonDetails` 仍只在展开时序列化，避免列表提前处理全部证据。

JSON、代码、配置原文和 Markdown 代码块的复制入口统一在内容区左上格式工具组，邻近格式标签；没有格式标签时仍从左侧开始。`CodeBlock` 工具条按自然顺序左对齐，不对 Tooltip 包装 span 设置自动边距。`JsonEditor` 的复制位于字段标签及展开控制所在的同一左侧组，编辑区之后仍按“应用本地配置、格式化”的顺序提供动作。技能文件工作区将复制放在左侧文件名旁，重命名和删除仍在右侧；不移动表格行操作或 CodeEditor 搜索。复制成功 Toast 仍是全局右上三秒自动关闭，与内容区复制入口的位置分别管理。

## 主题与组件语义

`useTheme()` 提供当前账号的主题快照和解析后的明暗模式。ThemeMenu 使用共享 IconButton，按浅色、深色、跟随系统循环，并将选择保存到本人账号。系统模式监听 matchMedia，其他标签收到同账号的新修订通知后重读。匿名入口继续使用浏览器的旧 `agent-platform:theme` 显示偏好。编辑器保持实例并通过上下文更新配色。[主题管理](../features/appearance/README.md)

组件从 `tokens.css` 读取 surface、text、border 和 primary 等语义色。兼容变量 accent 与 brand 引用默认商务蓝 primary，导航选中项使用 accent-background/accent-foreground。流动焦点有独立 token，错误、成功、警告与信息保留独立语义。浅/深主题中的 Markdown、JSON、菜单、日期、CodeMirror 及 JDM 同时消费对应主题，禁止全局反色。独立 Panel 为 12px 圆角、细边界与极浅阴影；目录和内部 Panel 保持平面。

返回/返回列表及页头编辑配置使用 `ui-header-action`，桌面由`--control-height-compact`统一为28px；手机/粗指针实际44px触达盒，伪元素向内绘制28px可见框，不覆盖相邻按钮。其他按钮继续small28/medium32/large36。普通toolbar居中，带直接Field的筛选toolbar和`filter-bar`清除Field外部下边距并按控件底边排列；领域grid同时使用filter-bar时须保证选择器优先级，防止被后加载共享display:flex覆盖。

当前文档已结合源码、组件测试及本轮Chrome视口检查；

## 请求与成功反馈

应用根覆盖登录和认证内容装配 `ToastProvider`，以租户/账号 key 重建；路由切换保留提示，退出或更换身份清空。独立Feedback缺Provider时提供本地兜底，不能静默丢弃错误；需要成功提示的独立宿主应显式接入Provider。

```tsx
const toast = useToast();
// 示意：业务必须先完成提交和必要的权威重读，再报告保存成功。
toast.notify("配置已保存");
toast.notify({ message: "已复制", key: "copy-preview" });
```

Toast 固定在全局视口右上角，桌面距上方安全区16px、右侧20px；手机顶部安全区及两侧16px内右对齐，长内容局部换行。卡片按内容收紧宽度，按success/error/info显示可辨图标、细边界与柔和阴影。成功/信息默认3秒自动关闭，错误默认持久，最多3条，以key（默认message）去重；悬停/聚焦暂停剩余时间，不自动抢焦点。

Toast 通过 `modalStack.subscribe/getActiveSurface` 只读观察当前浮层，在活动模态内Portal，避免背景inert隐藏反馈；关闭浮层后回到body，不改变背景隔离或焦点锁。每条提示的倒计时对象随Provider项目保留，Portal换宿主仍累计原剩余时间。模态祖先不设置transform/filter/perspective等固定定位包含块。请求错误使用持久Toast；已提交但重读失败及结果未知保留业务阶段，只重读/核验；人工批准仍由业务明确操作。

## 二级任务页与来源

`hooks/useListLocation.ts` 的 `useListPage()` 对外使用 0 起始页码，在 URL 中使用 1 起始 `page`，其余筛选与 fragment 保留。非法、非整数及超过 10000 页的输入回到首页，首页省略 `page`。应用数据路由的 setter 读取即时路由状态，因此同轮筛选更新和旧回调不会覆盖新筛选。

二级页通过 `withReturnTo(target, pathname + search + hash)` 携带目录位置，再以 `useReturnTo(fallback)` 提供安全返回。`safeReturnTo` 拒绝外站、协议相对地址、控制字符、反斜杠、异常编码和超过 2048 字符的路径；无有效来源时使用安全 fallback，fallback 也无效时使用站内根路径。自引用来源在组合/读取时省略或回退。目标 query/fragment 原样保留其含义；URL 只承载现有导航状态，禁止放入秘密、正文或表单草稿。

```tsx
// 示意：表单、实际提交、防重、权限和dirty均由功能模块负责。
const backTo = useReturnTo("/connections");
<TaskPage
  title="新建连接"
  backTo={backTo}
  footer={
    <Button type="submit" form="connection-form">
      创建连接
    </Button>
  }
>
  <form id="connection-form">{/* 实际连接字段 */}</form>
</TaskPage>;
```

## 工作区与章节布局

`TaskPage.layout` 默认 document，保留原文档流。迁移后的页面显式选择 `layout="workspace"` 并提供 navigation/toolbar/footer；或者直接使用 `WorkspaceFrame/SectionedTask` 的 header/navigation/toolbar/footer 插槽。桌面且视口高度至少 640px 时，壳层给显式工作区分配剩余高度，页头和操作保留，仅正文纵向滚动；手机/矮视口使用文档流和粘性操作。未迁移页面不会被全局 overflow 截断。

`scroll="content"` 是默认正文滚动；只有已管理消息/画布滚动的内容使用 `scroll="delegated"`，并自行设置内部 flex/grid、min-height:0 和明确滚动区。不能层层叠加 WorkspaceFrame，也不能把容器当路由保护或状态宿主。`SectionedTask` 仅要求 navigation，不内置当前章节 state；业务继续保留访问过的表单、聊天和未应用 JSON 实例。

WorkspaceFrame 页脚统一拥有顶部分割线与上下间距；嵌入其中的 Pagination 不重复添加自身顶线、上方内边距或外边距。独立使用的分页保留原有分隔，分页状态、按钮顺序和手机触达不变；固定页脚及手机粘性布局仍由 WorkspaceFrame 管理。

## 动作菜单契约

目录显式传`presentation="inline"`，直接显示现有动作，中性quiet图标及主题hover。设置等低频菜单继续使用默认menu；两种展示共用权限、禁用、异步和生命周期，不能复制另一套动作定义。

`ActionMenu({label?, contextLabel?, items, triggerVariant?})` 的每项使用稳定 `id`、可读 `label`、`onSelect` 及可选 `disabled/danger/icon/group/description`。默认省略号触发器的可访问名称为“更多操作”，应尽量用 label 加上对象名；明确需要文字入口时使用 `triggerVariant="label"`。目录传入 `contextLabel` 的真实对象名称：700px 以下在菜单顶部完整换行显示，避免表格横滚后失去对象身份；桌面隐藏该行，菜单通过 aria-describedby 关联完整名称。该说明不是 menuitem，不加入键盘动作序列，也不截断名称。图标为装饰，description 独立描述禁用原因。相邻 group 或危险级别改变时分隔，调用方把危险项放在末尾。方向键、Home/End移动焦点并跳过禁用项，Enter/空格执行，Escape关闭后恢复触发器，Tab或外点允许继续当前任务。菜单通过固定定位 portal 避免表格裁切，父级为 dialog 时保持在其焦点边界内。

ActionMenu 与 Select 共用 `popupPosition.ts`：边界取活动 dialog（优先）或最近 `data-workspace-boundary/main` 与 viewport 的交集，按剩余空间翻转、缩宽和约束位置。壳层及 WorkspaceFrame 标记工作区边界，首列弹层不覆盖导航；滚动、窗口/触发器/弹层尺寸变化后重新定位。

Select 的选项容器独立滚动，重新定位时按完整选项内容和搜索区高度判断展开方向，不能把外壳限高后的可见高度当成完整内容。

`onSelect` 可以直接打开业务弹层；调用前先将焦点稳定到触发器，使确认层关闭后不会尝试返回已卸载的菜单项。若返回 Promise，菜单等待完成、同步防止重复执行，并将当前打开周期的失败显示为可访问错误后允许重试；成功关闭并恢复仍由菜单拥有的焦点。关闭或卸载不会撤销请求，旧完成不会关闭重新打开的菜单。长事务、已提交后的权威重读及业务上下文失效仍由功能 Hook/确认弹层负责，不能传入吞错后 resolve 的回调。

## 异步确认契约

```tsx
<ConfirmationDialog
  open={confirmationOpen}
  contextKey={`${policy.id}:${policy.active_version}:${change.revision}`}
  title="发布策略"
  description="发布所选候选，替换当前生效版本。"
  confirmLabel="确认发布"
  onClose={() => setConfirmationOpen(false)}
  onConfirm={async () => {
    // 示例：真实调用必须带原 CAS、幂等键和权限校验。
    await publishCurrentChange();
    await reloadAuthoritativeState();
  }}
>
  <MetadataList items={[{ label: "策略", value: policy.name }]} />
</ConfirmationDialog>
```

1. `contextKey` 必须来自当前对象和权威修订/版本，不可始终传入固定字符串，也不可仅使用打开时保存的旧快照。当前选择或版本变化会作废旧确认。业务层需将影响动作合法性的状态纳入 key 或主动关闭。
2. `onConfirm` 应等待实际API及权威重读，失败抛出异常；不可传入会吞异常的旧 `useMutation.run`。失败以持久Toast提示，窗口与输入保留，按钮恢复可用，用户可选择取消或受控重试。
3. 提交以同步 ref 防止同一轮事件重复请求，pending 时禁用按钮和退出；这不是网络取消功能。页面卸载或对象变化不撤回已发送请求，迟到结果不会关闭新确认。
4. 打开时焦点落在安全的取消按钮。Tab 循环；未提交时 Escape/遮罩可取消；关闭时焦点返回仍存在的触发器。背景添加 `inert` 和 `aria-hidden`，关闭后恢复原属性与滚动状态。
5. Drawer 复用浮层生命周期，关闭按钮先获得焦点。导航点击应由壳层主动关闭抽屉。
6. 业务动作必须记录本次 API 是否已提交成功。如果 API 成功而随后刷新失败，同次确认重试只重读；页面使用 `reloadConfirmedState` 呈现“操作已提交，但状态刷新失败”。该提交标记由页面拥有，不在通用弹层中推断。

## 验证

`pnpm --dir web exec vitest run src/components` 覆盖 Select 的搜索/键盘/受控值/fieldset/模态 Tab/Escape，站内约束错误，Tooltip 的焦点所有权，Markdown 表格/代码/HTML/图片/危险链接，JSON 格式化/复制/拒绝保稿，以及取消零请求、单请求、pending 锁定、焦点循环/恢复、版本失效、迟到响应隔离及抽屉清理。组件测试不代替页面权限/CAS 测试或真实浏览器响应式验收。

## 可选页容量

`Pagination`接收`page/total/onChange/pageSize/pageSizeOptions/onPageSizeChange`，统一提供10/25/50/100，通用默认25，特定证据显式保留原10条默认。所有分页调用方接入容量回调与真实limit/offset，本地证据同步slice。采用usePagination/useListPagination原子更新容量与page=0；page>0时即使total收缩也保留退路。组件不伪造服务端总量。

## 表格与一级行操作

DataTable支持fixedColumns=none/first/last/both（默认none）、stickyHeader（默认true），不把证据最后一列猜成操作。独立表头底色与正文区分；0.5px横线两端各内缩14px，无外框或竖线，窄容器只固定操作列。EllipsisText保留完整Tooltip，ActionMenu的presentation=inline复用动作/权限，删除入口quiet、确认primary。

## 日期时间与范围选择

`DateTimeRangePicker({value,onChange,validateRange?,disabled?,readOnly?,id?,aria-*})` 由 `components/ui` 导出。具名值 `DateTimeRangeValue` 为 `{start:string,end:string}`，字符串按浏览器本地时间解释，可单端留空。外部仅一个范围摘要控件；一个非模态下拉内统一编辑起止，按最终界面要求展示左侧单月历和右侧当前端点的三列平面时分秒列表，不使用两个独立弹层或灰色转盘盒子。切换开始/结束复用同一月历和三列，手机在同一面板内分区，日期和数字选项至少44px触达。

日历按周一开始，端点实色、范围浅底。时间列固定24/60/60项，滚轮、触摸/滚动条滚动、点击和方向键共用一个受控值，选中项自动定位。最近一周从点击时本地时刻往前7个日历日，最近一月/三月按日历月减并clamp短月末日；快捷只改面板草稿。确定范围才回写两端，取消、Escape、外点不回写；面板清空和摘要尾端清空图标一次回写两个空串并关闭，是否查询仍由业务决定。

```tsx
// 示意：确定只更新表单草稿，应用查询仍由业务显式触发。
<Field label="接收时间范围" hint={`本地时区：${browserTimeZone()}`}>
  <DateTimeRangePicker value={range} onChange={setRange} />
</Field>
```

`validateRange`可提供原始offset/UTC时刻的顺序校验，供业务精确保留夏令时折叠时段旧链接。组件先校验各端真实本地日期；未提供validator时按本地时刻及小数秒比较，非法输入保留且错误在面板就地显示。共享 `date-time/localDateTime.ts` 的 `isoToLocalDateTime`要求显式Z/offset；`localDateTimeToUtc`拒绝非法日历、夏令时空隙及转换后UTC年份越界，保留最多6位小数秒。业务在本地显示文本完全未修改时应复用原始ISO，不能仅用Date的毫秒值比较更高精度范围。`formatUtcDateTime`仅用于平台已知UTC字段，无offset按UTC解释，非法历史值保留原文。

单点基础 `DateTimePicker` 使用同一非模态浮层，实际Input接收Field标签、ref、表单属性及严格customValidity。日历方向键、Home/End、Page Up/Down与Enter可选择日期，月份切换clamp短月。两个组件共用 `useDateTimePopover`，复用活动dialog/工作区边界、OverlayActivityScope隐藏及禁用/卸载清理；弹层Enter不能提交外层业务表单。Range手机用positionPopup可选fillHeight放宽最大可用高度，仍按内容自然高度显示；Select/Menu默认定位不变。

验证入口为 `components/date-time`、`components/controls.test.tsx`、Select及FoundationInteractions测试，覆盖Field/受控校验、年界/DST、精度/取消/清空、导航、时间滚动/点击/键盘及父模态/活动隐藏。schedule原入口保留旧分钟/秒格式并复用日历校验，已有补跑测试继续验证。浏览器实际滚轮和四视口视觉另行验收，不把jsdom当作真机触摸证据。
