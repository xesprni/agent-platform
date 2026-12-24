---
name: Agent Platform管理台
description: 支持账号配色、明暗模式与阅读偏好的 shadcn 操作工作区
colors:
  primary: "#b54708"
  primary-foreground: "#ffffff"
  primary-hover: "#9a3906"
  brand: "#b54708"
  page: "#ffffff"
  sidebar-surface: "#f4f5f7"
  surface: "#ffffff"
  surface-subtle: "#f7f8fa"
  surface-hover: "#eef0f4"
  text: "#111827"
  muted: "#5c6675"
  border: "#e3e6ec"
  control-border: "#b9c0cc"
  table-header-surface: "#f7f8fa"
  table-header-text: "#475467"
  selected-surface: "#fff5eb"
  accent-foreground: "#9a3906"
  danger: "#c62828"
  danger-foreground: "#ffffff"
  danger-hover: "#a11d1d"
  danger-subtle: "#fef3f2"
  success: "#0f7646"
  warning: "#a15c07"
  info: "#1d5fbf"
  primary-dark: "#ffab70"
  primary-foreground-dark: "#2e1508"
  primary-hover-dark: "#ffc396"
  brand-dark: "#ffab70"
  page-dark: "#1b1b1e"
  sidebar-surface-dark: "#141416"
  surface-dark: "#202024"
  surface-subtle-dark: "#27272c"
  surface-hover-dark: "#2c2c33"
  text-dark: "#f2f2f4"
  muted-dark: "#a8a8b3"
  border-dark: "#313138"
  control-border-dark: "#52525c"
  table-header-surface-dark: "#25252a"
  table-header-text-dark: "#d6d6de"
  selected-surface-dark: "#3d2415"
  accent-foreground-dark: "#ffc396"
  danger-dark: "#ff857d"
  danger-foreground-dark: "#260806"
  danger-hover-dark: "#ffa6a0"
  danger-subtle-dark: "#381c1a"
  success-dark: "#6ee09b"
  warning-dark: "#f0c56c"
  info-dark: "#8ec0ff"
typography:
  headline:
    fontFamily: '-apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", "Segoe UI", sans-serif'
    fontSize: "24px"
    fontWeight: 650
    lineHeight: 1.35
    letterSpacing: "-0.4px"
  title:
    fontFamily: '-apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", "Segoe UI", sans-serif'
    fontSize: "16px"
    fontWeight: 650
    lineHeight: 1.35
  subtitle:
    fontFamily: '-apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", "Segoe UI", sans-serif'
    fontSize: "15px"
    fontWeight: 650
    lineHeight: 1.35
  body:
    fontFamily: '-apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", "Segoe UI", sans-serif'
    fontSize: "14px"
    lineHeight: 1.7
  label:
    fontFamily: '-apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", "Segoe UI", sans-serif'
    fontSize: "12px"
    lineHeight: 1.6
  control:
    fontFamily: '-apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", "Segoe UI", sans-serif'
    fontSize: "13px"
    lineHeight: 1.4
  code:
    fontFamily: '"SFMono-Regular", Consolas, monospace'
    fontSize: "12px"
    lineHeight: 1.7
rounded:
  compact: "5px"
  control: "8px"
  surface: "12px"
  overlay: "16px"
  workspace: "20px"
  navigation: "10px"
  pill: "9999px"
spacing:
  space-1: "4px"
  space-2: "8px"
  space-3: "12px"
  space-4: "16px"
  space-5: "20px"
  space-6: "24px"
  space-8: "32px"
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.primary-foreground}"
    typography: "{typography.control}"
    rounded: "{rounded.control}"
    padding: "3px 8px"
    height: "28px"
  button-secondary:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    typography: "{typography.control}"
    rounded: "{rounded.control}"
    padding: "3px 8px"
    height: "28px"
  button-quiet:
    backgroundColor: "transparent"
    textColor: "{colors.text}"
    typography: "{typography.control}"
    rounded: "{rounded.control}"
    padding: "3px 8px"
    height: "28px"
  button-danger:
    backgroundColor: "{colors.danger}"
    textColor: "{colors.danger-foreground}"
    typography: "{typography.control}"
    rounded: "{rounded.control}"
    padding: "3px 8px"
    height: "28px"
  button-primary-hover:
    backgroundColor: "{colors.primary-hover}"
  input:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    rounded: "{rounded.control}"
    padding: "3px 8px"
    height: "28px"
  navigation-item:
    textColor: "{colors.muted}"
    rounded: "{rounded.control}"
    padding: "4px 8px"
    height: "32px"
  navigation-item-current:
    backgroundColor: "{colors.selected-surface}"
    textColor: "{colors.accent-foreground}"
  status-neutral:
    backgroundColor: "{colors.surface-subtle}"
    textColor: "{colors.muted}"
    typography: "{typography.label}"
    rounded: "{rounded.compact}"
    padding: "3px 8px"
  panel:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.overlay}"
    padding: "20px"
  choice-row:
    textColor: "{colors.text}"
    padding: "8px 0"
  toggle:
    textColor: "{colors.text}"
    height: "28px"
---

# Design System: Agent Platform管理台

## Overview

**Creative North Star: "清晰可核验的操作工作区"**

基于 shadcn/ui 的克制双主题工作台。账号主题色用于主要动作、当前导航、页签与键盘焦点，默认使用琥珀橙。浅色模式以清爽中性浅灰外壳（`#f4f5f7`）衬托纯白工作区（`#ffffff`），搭配通透浅灰辅助面与细腻边界。深色模式使用深黑曜石外壳与分层炭灰背景。界面沿用系统中文字体。同一对象的编辑、协作和证据围绕一个完整主区展开，信息层级由真实对象、修订、状态与主动作建立。

分组依靠排版、留白和轻分隔。目录使用对齐列表，长任务使用分区；画布、消息和编辑器获得首屏可用空间。权限、审核和权威结果始终清楚，紧凑布局保留触达面积与未提交内容。

**Key Characteristics:**

- 全宽主区，紧凑标题与工具条。
- 中文任务语言，真实修订、状态与证据。
- 所选配色强调主动作与当前位置，状态标签使用各自的语义色。
- 浅色、深色与跟随系统共用语义 token。
- 低频参数渐进展开，访问过的编辑器保留实例。
- 桌面信息密度与移动触达分别约束。

本文件从当前实现提取：颜色、间距和尺寸以 [tokens.css](web/src/styles/tokens.css) 为源，shadcn 映射见 [shadcn.css](web/src/styles/shadcn.css)，字级与业务门面以 [基础样式](web/src/styles/base.css)、[共享组件样式](web/src/components/ui.css) 为证据。frontmatter 无后缀颜色对应浅色，`-dark` 对应深色；业务样式始终引用语义变量，不在页面选择具体色值。

## Colors

### Primary

`primary` / `primary-foreground` 用于主操作按钮。默认橙色在浅色模式使用深橙底白字，深色模式使用杏橙底深棕字。`primary-hover` 表达悬停。导航选中项和用户消息使用 `selected-surface` 底色，选中项文字与图标使用 `accent-foreground`。兼容变量 `accent` 与 `brand` 统一引用 `primary`。

### Secondary

输入焦点使用当前预设的强调色渐变。成功用绿，警告用金黄，失败用红，信息用蓝，状态文字与图标同时说明结果。

### Neutral

`page` 承载页面，`surface` 承载工作内容，`surface-subtle` 承载代码和辅助内容。`text` 与 `muted` 区分主次阅读；`border` 划分内容，`control-border` 使输入边界可辨。数值以 frontmatter 为准。

### Named Rules

**The Authoritative State Rule.** 成功、警告、错误、信息与中性状态必须同时提供文字；颜色和加载动画只表达当前展示状态，未知结果不能映射成成功。

## Typography

使用本机系统字体，中文回退为 PingFang SC / Microsoft YaHei；不增加外部字体网络请求。系统字体现有角色是操作界面正文与标题，不另设展示字体。代码与技术 ID 使用等宽字体，表格和事实数字使用等宽数字特性。

### Hierarchy

- **Headline**：页标题，使用 `headline`；对话框和抽屉按自身组件使用较小标题。
- **Title / Subtitle**：区标题与子区标题，使用 `title` / `subtitle`。
- **Body**：正文与消息使用 `body`；表格、表单与工具条采用更紧凑的控制文字。
- **Label**：说明、事实标签和状态使用 `label`，保留可读对比度。
- **Control / Code**：动作使用 `control`；JSON 阅读与编辑使用 `code`。

**The Task Language Rule.** 标题直接说明对象或任务；不添加装饰性英文眉题。技术 ID、协议名与代码保留原值。

## Layout

下列尺寸为标准字号与紧凑密度的默认值。个人设置支持三级字号、两档内容密度，以及经典或浮动两种桌面导航模式。

桌面主区以20px圆角、细边界与轻环境阴影嵌入外壳（8px外侧留白），内容内边距为上24px、横向24px（中屏收紧为20px/16px）；Header和侧栏连成一体外壳。公共页头标题为18px/28px，导航分组标题使用12px次级文字建立清晰主次，导航选中项采用10px圆角、轻语义描边与左侧激活指示条。手机主区取消外侧留白、边框阴影与大圆角。

空间以四像素节奏组织，使用 frontmatter 的 `space-*`。同组紧凑、区组拉开。桌面侧导航宽度为 `sidebar-width`（216px），中屏（≤1100px）缩为（184px）；主区使用全部剩余宽度。表单通过分区与字段网格控制阅读长度，说明段落可限制为（72ch），整体页面不设固定阅读宽度上限。

显式采用 WorkspaceFrame / SectionedTask 的页面，在正常桌面（宽度≥761px、高度≥640px）固定标题、章节、动作和分页，内容在明确区域滚动；画布与聊天通过委托布局接收剩余高度。手机（≤760px）与矮窗口（≤639px 高）回到可达文档流，操作区可粘在底部。侧导航在手机使用抽屉。宽表格、代码与画布只在自身容器内滚动。

桌面按钮、单行输入和选择器默认 small（28px），显式 medium（32px）、large（36px）；这些是默认高度或最小高度，内容可按组件契约增高。控件断点（≤700px）及粗指针下采用至少（44px）触达；壳层断点与控件断点各自服务对应布局，不合并成单一断点。布局与键盘顺序保持一致。

同一详情的页签统一内容表面、内边距和整体宽度。记录依据实际内容容器宽度重排，不能只看窗口断点；侧栏压缩后的中间宽度也需验证。普通动作行垂直居中；筛选行消除直接子 Field 的外部下边距，再按控件底边对齐。元信息、未保存提示和放弃动作按语义成组，宽度不足时整组换行。

**The Single Workspace Rule.** 同一对象的工作视图共享完整主区，切换时保留必要实例与草稿；协作不新增挤压画布的右栏。

## Elevation & Depth

层级依靠温润浅/深表面色阶、细边界、留白与分层阴影令牌（`--shadow-control`、`--shadow-panel`、`--shadow-workspace`、`--popup-shadow`、`--shadow-overlay`）。独立 Panel 带轻层次阴影，目录容器与嵌套分区无阴影；下拉菜单、选择器、日历与 Tooltip 复用随主题变化的 `popup-shadow`。受保护对话框和抽屉使用 `shadow-overlay` 与伪元素承载的毛玻璃遮罩（`backdrop-filter: blur(5px)` 置于 `.overlay-backdrop::before`，确保模态祖先不含包含块副作用）。Toggle 滑块使用 `--shadow-thumb`。

动效只表达状态，统一使用 `90ms / 140ms / 200ms / 260ms` 节奏与 `cubic-bezier(0.22, 1, 0.36, 1)` 缓出曲线及克制弹簧曲线。共享控件、表格行、导航与页签采用 140ms 色彩/边界/阴影反馈；按键提供轻按压触感，下拉箭头与折叠箭头平滑旋转；下拉选择框、操作菜单与日期浮层轻缩放淡入，Tooltip 使用 140ms 轻上浮淡入，Disclosure 展开平滑显现。模态遮罩与面板在 200ms 内入场、140ms 内退场（居中弹窗移动 10px，抽屉移动 36px）；Toast 使用 260ms 侧滑入场并配语义左饰条；骨架屏使用扫光动画，运行/清理中状态图标旋转提示；导航激活条与图标轻微弹性确认位置，桌面侧栏与主区边缘同步滑动 200ms 且可中途反向。浮层祖先不使用 transform/filter/backdrop-filter，保证内部 Toast 与弹出层继续相对视口定位。输入控件仅在聚焦期间让三段平滑渐变在原有边框内流动。遵循 `prefers-reduced-motion`，减少动态时停止扫光、旋转与入场动效并保持静态焦点与清晰反馈。

## Shapes

控件使用 `rounded.control`（8px），子卡片、代码块与浮层菜单使用 `rounded.surface`（12px），独立 Panel 与对话框使用 `rounded.overlay`（16px），状态标签与开关轨道使用 `rounded.pill`，紧凑菜单项与行内标记使用 `rounded.compact`（5px）。目录容器与嵌套 Panel 恢复平面，嵌套区以轻分隔和较小留白表达关系。圆角不用于给每一层内容制造独立卡片。

## Components

组件生成配置为 [components.json](web/components.json)，采用 new-york / neutral / CSS variables。shadcn 源码位于 `web/src/components/ui/`，业务兼容入口为 [ui.tsx](web/src/components/ui.tsx)，职责与使用示例见 [组件说明](web/src/components/README.md)。业务页面复用共享按钮、输入、选择器、表格和提示；成熟第三方画布保留其组件体系。

### Buttons

主动作使用 primary，普通动作使用 secondary，低强调动作使用 quiet，删除入口使用与其他行操作一致的 quiet，确认使用 primary；其他已有高影响动作按自身契约使用 danger。返回及页头编辑配置显式使用 `ui-header-action`，桌面可见28px；手机/粗指针实际44px触达盒内绘制28px可见框。普通动作统一采用28/32/36px阶梯。默认 `type="button"`，提交显式指定。刷新、复制等辅助动作用 Lucide 图标与站内 Tooltip，保存、创建等主动作保留文字。IconButton 始终有可访问名称；焦点使用共享静态渐变边框及清楚轮廓，强制色彩模式保留系统 outline，禁用态保留文字并禁止重复操作。

### Chips

Status 将真实服务端状态映射为图标、中文文字与语义颜色。未知状态保留原值与中性色，不推断成功；技术状态原文可通过站内提示查看。

### Cards / Containers

目录使用连续的中性工作区，二级配置使用主题内容面；分组优先使用标题和留白。独立 Panel 使用细边界、圆角和极浅阴影，内部 Panel 不叠加边界、圆角或阴影；独立内容边界与危险操作组才用轻分隔。WorkspaceFrame 管理固定区和滚动区，不隐式发请求。长任务按用户目标分区，访问过的编辑器保留实例和未提交内容。

### Inputs / Fields

Field 关联标签、说明和错误，单行输入使用清楚边界，placeholder 维持可读对比度。错误就地显示，不使用浏览器校验气泡。Select 使用自绘 listbox，支持键盘、可搜索模式与最近对话框内的浮层。长时区列表按 IANA 快照生成，服务端仍校验标识；日期时间使用明确格式说明与领域校验。

输入、文本域、选择触发器、选择搜索、JSON/代码编辑器和聊天输入区在原有边框内呈现随所选配色调整的流动焦点；常规模式不改变边框宽度与布局，不叠加 outline、光环或第二层边框。复合输入由外壳统一呈现边界。失焦或禁用后停止流动，错误保留红色边框；减少动态效果时保持静态焦点，强制色彩模式保留系统 Highlight 边框与 outline，保证焦点可见。按钮与链接保留各自的键盘焦点反馈。

ChoiceRow 的复选位在左，对齐文字首行；说明位于文字下方，独立尾部动作不放进 label。必选修订说明原因，不只靠禁用复选框表达。启停使用 Toggle：表单内修改草稿并明确保存后生效，目录中由真实服务端结果更新，pending 禁止连点。

### Navigation

侧导航与顶栏共用中性主题表面，以所选主题的选中底色和强调文字标记当前页。全宽顶部Header固定48px高，经典模式下依次排列侧栏收起/展开开关与Agent Platform品牌（16px标题、20px标记），浮动模式下不展示顶栏侧栏开关按钮，右侧放主题及账号操作；侧导航从Header下方开始。桌面菜单项最小34px，13px文字、16px图标，分组标题采用12px次级文字建立清晰主次，以留白分组且不使用分割线；手机和粗指针保留至少44px触达。「个人设置 → 主题管理」的桌面导航提供经典与浮动两种模式：经典模式沿用顶栏单按钮收起/展开侧栏，浮动模式释放全部主区宽度并通过左侧边缘热区滑出毛玻璃浮层导航，点击浮层内「固定到左侧」后恢复经典模式并沿用原收起/展开逻辑，显示偏好保存到本人账号；手机导航继续使用独立抽屉。手机Header为56px，保留16px品牌标题与20px标记；≤420px隐藏用户名，个人安全入口保留图标和可访问名称。Tabs 通过文字、底部线与语义属性说明当前视图。目录名称直接链接详情，操作列与 RowActions 末端对齐，行操作一级展示，中性图标悬停使用主题色。

ActionMenu 基准宽 176px，图标、标签与分隔对齐，危险动作独立成组；打开项受活动对话框或工作区边界约束。手机菜单展示 `contextLabel` 的完整对象名并允许换行，便于在表格横滚后确认对象。Escape、Tab、方向键和焦点恢复由共享组件提供。

### Disclosure 与证据

低频连接池、预算和高级 JSON 通过 Disclosure 按需展开；表单默认保持挂载，收起不丢草稿，隐藏字段校验失败时展开。只读大证据可按需挂载。版本、运行与 trace 先给领域摘要，再提供原始 JSON。

JsonView 的对象和数组支持逐层折叠及整体展开/收起，并可切换原文；默认根展开、首层分支收起。结构视图受 600 可见节点、32 层及 100000 字符预算约束，达到上限明确提示，超大值降为完整原文，复制始终保留完整序列化值。JsonEditor 保留 textarea 和显式应用，可整体收起；收起只隐藏编辑区，不销毁输入或触发应用。JSON 编辑有格式化、复制和有界高亮；业务拒绝或抛错保留输入。JSON、Markdown 代码块和配置原文的复制统一位于左上，紧邻格式标签；Skill 复制紧邻文件名，其他文件动作独立放右侧。不得用对所有 span 的 auto margin 调整工具栏。Markdown 使用安全解析，原始 HTML 不执行，图片不自动发起远程请求；Skill 的编辑与预览共享整个文件包草稿，正文、ref 与脚本均可查看编辑；代码编辑器按语言高亮、切文件保留撤销，脚本不提供执行入口。

### 对话框与抽屉

确认框展示对象、修订与动作影响，按钮明确命名；提供焦点限制与恢复、取消、请求防重、失败留窗。已确认成功的复制、保存使用右上 Toast，默认 3 秒自动关闭，同类去重且最多 3 条；hover/键盘聚焦暂停剩余时间，不抢焦点。请求错误、冲突和结果未知使用持久Toast并提供受控重试或核验；原弹层、草稿与防重状态保留。字段及JSON校验仍就地显示。凭据轮换使用紧凑表单与修订 ChoiceRow，公开 JSON 在独立阅读层查看；不能用关闭界面表示撤销已发送请求。

### 自动预览与配置帮助

运行配置由紧凑入口打开独立阅读层，打开即自动加载；编辑变化后 300ms 防抖，不再增加一个大区块按钮或二次生成动作。低频复杂参数使用灰色 HelpTip，提供 hover/focus 与点击说明。默认值由后端生成；新模型能力全部显式声明，历史读取解释独立保留。

### 对话与调试

消息是主区；无会话时直接输入，首次发送自动创建。会话选择、新建、下一轮目标版本和设置图标保持紧凑；保存新调试配置后继续当前上下文，下一轮采用明确目标，历史运行仍显示自身固定版本。会话设置在独立抽屉中，开关不改变消息与输入区尺寸。当前过程展示真实模型请求和工具步骤、时间及可证明耗时，默认最近3个实际调用，完整链与原始事件按需展开。用户消息靠右使用选中项底色、助手回复靠左使用主题内容面，空会话提供轻提示。输入为独立主题内容面，固定在可达底部；桌面消息区内部滚动，手机回到文档流，状态与未发送草稿保持可见。编写器横向铺满内容区，消息按助手靠左、用户靠右排列，不再设置居中窄阅读列。每条完整消息提供原文复制，成功使用Toast，失败可继续重试，代码块的独立复制保留。

### Tables 与分页

表格没有外框和竖向网格。表头使用独立不透明的 `table-header-surface/text`，浅色为 `#f2f0ec/#514a43`、暗色为 `#272727/#d4d4d4`；固定表头同色。表头底线和非末行分隔为0.5px，两端各内缩14px；线条使用共享轻分隔token，不参与布局和点击。不能用完整单元格border代替内缩线，也不能让高优先级通用伪元素规则覆盖首尾内缩。主列与操作列按DataTable明确配置固定，窄容器只保留操作列固定。

分页按钮与条数选择器桌面均28px，手机44px触达；hover使用主题色。默认25条，统一可选10/25/50/100，特定证据列表可显式保留原10条默认。容量变化同时归首页并调整真实limit/offset，目录URL及返回来源保留筛选与页容量。

## Do's and Don'ts

### Do:

- **Do** 先呈现对象、修订与状态，再给出当前主动作和工作内容。
- **Do** 用共享 token、组件与功能样式分层组织界面；JDM 覆盖限定在宿主中。
- **Do** 保留权限、未提交内容、错误与结果未知的可继续入口。
- **Do** 让画布、消息与编辑器获得完整主区，移动端保留触达面积。
- **Do** 用实际长内容、键盘操作和异步状态验证布局，记录真实证据。

### Don't:

- **Don't** 添加装饰性英文眉题、层层圆角卡片或给目录与嵌套分区重复加阴影。
- **Don't** 在业务页建立第二套按钮、选择器、日期弹层或原生 `title` 提示。
- **Don't** 使用 `window.confirm/alert/prompt`，或用前端展示替代权威状态。
- **Don't** 用纵向 Field 包装复合 Checkbox，或把独立按钮嵌入其 label。
- **Don't** 通过缩小手机触达、清空拒绝的 JSON 或卸载表单来换取紧凑布局。

## 页面加载与验证

列表操作栏复用 `list-actions.css`：文字描边按钮固定80×28px、圆角6px，窄屏/粗指针高度40px；编辑、查看、日志用蓝色，启用/恢复/发布用绿色，停止/暂停用黄色，删除用红色，禁用用中性色。操作始终单行，由 RowActions 按实际列宽将末尾操作收进“更多”菜单，原动作组件持续挂载以保留确认及结果核验状态；不覆盖邻列。连接、资源、计划目录为文字动作预留360px操作列。启停先展示对象与影响并二次确认，删除沿用原因及CAS确认；确认前与取消均不写入，未知结果只核验不重发。详情低频菜单仍保留，列表内原图标动作显示完整文字。列表表头统一居中。

列表筛选统一显式接入 `list-filters` 共用样式：普通搜索与选择字段桌面宽260px，时间范围宽360px，高32px，标签高20px并与控件间隔8px；按钮组和输入顶边对齐，空间不足按组换行。700px及以下字段自适应容器、控件高40px。公共控件圆角为6px，表格外框、行操作与分页同步；保留状态、主题色、焦点和独立浮层的语义。新增列表复用此入口，避免另写一套筛选尺寸。

业务路由在 `web/src/app/pages.ts` 中使用模块级 React.lazy 声明，仅在认证通过并访问对应页面时加载；首次进入时布局内 Suspense 提供骨架反馈，站内导航等待下一页代码期间保留当前内容。登录页和身份上下文持续挂载，切换主题、章节不通过 key 重建草稿。JDM 第三方 CSS 随画布的 jdmSetup 一起加载，目录和登录不再下载该样式。

## Workflow 编排组成

流程画布顶部以触发入口、执行流程、结果投递三段建立阅读顺序，旁边提供当前草稿资源引用。节点库按判断与分支、数据与连接、工具与智能、流程控制分组，支持按名称和用途搜索。画布保留八个常用节点入口，流程级选项收进“流程设置”。入口与资源使用真实目录及固定修订，异步投递继续引用独立目标，配置抽屉复用原表单与唯一草稿。节点摘要展示真实执行协议，不将Skill或MCP画成未实现的直接执行节点。

Workflow 的规则集、条件分支、分支汇合保留为画布工具栏一级操作，节点库优先显示“判断与分支”。执行摘要与规则卡片展示实际引用的规则行数及分支数，连线保留条件出口与默认路径标签，运行证据区分命中与SKIPPED。

桌面Workflow工具区采用紧凑排版：标题18px、工具控件与页签28px，组成概览为横向信息条，间距4–8px；可用高度通过原flex布局交给流程画布。窄屏保持原触控尺寸与换行，详情抽屉及保存/审核操作持续可达。

节点按类型定义职能。属性栏统一四区：职能、输入数据格式（JSON Schema与来源映射）、执行配置（本节点规则集/Skill/API/SQL等）、输出数据格式（JSON）。节点内不嵌套Workflow；新节点库移除子Workflow入口。已有历史policy节点只提示迁移，保留原记录。规则集节点可直接编辑本节点的规则表达式，数据/特征输出格式从实际字段定义生成，避免保存第二份冲突契约。

判断、规则集、Skill、API、Database 各自配置，由外层 Workflow 串联。普通节点从基本信息到选择输入，再到执行配置。分支汇合在基本信息后直接配置路径映射。规则集另有输出格式和调试步骤。步骤栏与前后导航固定，允许跳步，切换保留未应用的输入。返回画布不会自动保存或发布。
