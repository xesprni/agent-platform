# Agent Platform 管理台

React 18 + TypeScript + Vite，使用真实 JDM Editor 1.52.0。管理台直接调用 `/admin/riskcenter` API，不包含假登录、成功兜底或演示数据。

## 启动与验证

```sh
pnpm install --frozen-lockfile
pnpm dev
pnpm typecheck
pnpm lint
pnpm test
pnpm build
```

开发服务器通过 `VITE_API_TARGET` 可覆盖代理目标，默认将 `/admin/riskcenter`、`/api/riskcenter` 和 `/rpc-api/riskcenter` 代理到 `http://127.0.0.1:8080`。跨域部署时通过 `VITE_API_BASE_URL` 指定管理 API 的完整前缀并配置后端允许源。生产静态服务需支持 SPA 回退，并为 WASM 设置 `Cross-Origin-Opener-Policy: same-origin` 与 `Cross-Origin-Embedder-Policy: require-corp`。不得把服务密钥写入 Vite 环境变量。

### 在独立挂载卷上开发

卸载工作卷前先停止该卷上的开发服务。终端启动的 Vite 用 Ctrl+C 停止，交给 Supervisor 托管时应先停止对应程序，避免自动重启。强制卸载可能让正在运行的原生程序失去文件映射，重新挂载到原路径也无法修复旧进程。

在 macOS 上，若项目与系统临时目录分属不同卷，`pnpm dev` 的[启动脚本](scripts/dev.mjs)会优先从临时卷运行当前 Vite 依赖的 esbuild。程序已在临时卷上或显式指定了 `ESBUILD_BINARY_PATH` 时沿用原路径。其余情况每次启动仅复制一份可执行文件到独立临时目录，正常退出时回收。强制杀死进程可能留下临时文件。

[工作目录检查](scripts/dev-workspace.mjs)每 15 秒核对一次当前目录与原路径的设备号和目录号。目录不可访问或被替换时，开发进程报错退出。确认卷已挂载后重新执行 `pnpm dev`。可用 `pnpm exec vitest run scripts/dev-workspace.test.mjs` 验证，无需实际卸载卷。

直接运行 `vite` 会绕过这项保护。生产环境按[部署指南](../docs/deployment-guide.md)仅发布 `web/dist/`，运行时无须启动 Vite 或 esbuild。

## 模块与数据流

视觉依据见根目录 `PRODUCT.md`、`DESIGN.md` 和 `docs/design/console-surface.md`。`src/app/` 装配路由与导航，`src/styles/` 分离 token、布局、表单、表格和业务分区；画布、登录及共享组件样式靠近各自模块。主动作、当前导航和焦点共享账号的主题色 token，默认使用琥珀橙。浅色模式使用暖灰外壳、近白工作区、白色内容面和深橙底白字主按钮。深色模式的主按钮使用杏橙底深棕字。独立 Panel 使用细边界和极浅阴影，目录与嵌套分区不叠加阴影。

shadcn 源组件位于 `src/components/ui/`，公共业务组件从 `src/components/ui.tsx` 兼容入口导出，具体签名与示例见 `src/components/README.md`。涉及确认的动作使用 `ConfirmationDialog`，移动导航使用 `Drawer`；禁止新增 `window.confirm/alert/prompt`。确认框必须等待真实异步请求与权威刷新，失败留窗；不要把会吞掉异常的 `useMutation.run` 直接作为确认回调。对象或修订变化时更新 `contextKey`，避免把旧确认应用到新对象。长表格、JSON 和画布局部滚动，页面本身不横向溢出。

目录、任务页与画布使用完整主区宽度；WorkspaceFrame/SectionedTask固定标题、章节与动作，长内容分视图阅读。ChoiceRow让复选框对齐文字首行，Toggle区分目录即时动作和保存后生效的表单草稿；RowActions与操作列头末端对齐，省略号菜单使用图标、分组和工作区边缘避让。策略编排、Agent协作与验证记录各占完整主区，访问过的实例保留，仍只有一个路由Guard。

- `src/api/` 实现 Bearer 传输、Zod 响应校验与错误追踪。Access token 仅保存在内存。受保护的读取遇到 `AUTH_TOKEN_EXPIRED` 可刷新并重试一次，二次验证失败时保留当前会话供用户更正输入。
- `src/features/policies/`：策略/草稿治理、真实 customNodes 业务画布、节点内多上游输入合成、ZEN 条件与输出表达式编辑、模拟与服务端 trace、diff、发布历史和回滚。
- `connections/`：SQL/Doris/HTTP/Redis/Kafka 连接配置、测试、池指标和修订轮换；凭据不作为普通配置显示。
- `runs/`：评估提交、分页筛选、取消、原始运行/证据与快照回放。
- `agents/`：八页签配置、固定草稿调试、会话与 Bearer SSE、人工中断恢复；账号执行绑定、旧Doris兼容与私有执行回执。
- `schedules/`：interval/cron/IANA 时区、未来时刻预览、暂停恢复、手动窗口补跑与历史。
- `resources/`：复用模型、MCP、Skill 资源与真实能力测试。

业务 DAG 通过 `graphAdapter` 映射为自定义节点，仅将 `PolicyBundle.graph` 交给后端 Compiler/PolicyRunner；纯 JDM 保存在 `bundle.rules`。浏览器 WASM 只用于编辑辅助，正式模拟不在客户端计算。节点位置暂属编辑期状态，服务端图契约尚不含布局字段，重新加载时自动横向排列。

## shadcn、主题与证据阅读

`components.json` 采用 new-york、neutral、CSS variables；`src/styles/shadcn.css` 只导入 Tailwind theme/utilities，不注入 preflight，避免重置第三方画布。`@/` 指向 `src/`，`src/lib/utils.ts` 提供 `cn`。新增 shadcn 源组件放在 `components/ui/`，再由 `ui.tsx` 门面适配既有业务 Props，不让业务页直接形成第二套组件契约。实际依赖版本由 `pnpm-lock.yaml` 固定。

桌面紧凑控件 small/medium/large 为 28/32/36px，移动和粗指针至少 44px。登录后在「个人设置 → 主题管理」选择主题色、明暗模式、字号、侧栏布局和密度，预览后点「保存主题」。当前账号在其他设备登录时读取同一设置。顶栏的明暗切换与桌面导航开关也保存到本人账号。CodeMirror 与 JDM 共用解析后的明暗模式，JDM 同时使用账号主色。[主题模块与验证](src/features/appearance/README.md)

详情遵守摘要、章节、记录、原始证据的顺序。Agent 本人运行提供状态/固定修订筛选和分页，所选运行才读用量；Agent 版本原文按选择打开，差异按固定修订查询；资源历史选定修订才读取正文。连接表单与只读高级参数共用能力目录，按类型显示实际适用项，切换保留类型草稿及未应用 JSON，应用 JSON 保留其他协议的已知草稿，当前协议字段与未知扩展以本次输入为准；提交仅带当前协议适用参数与凭据，未知扩展交服务端校验。

JsonView 支持对象/数组逐层与整体折叠、结构/原文切换，达到节点/深度预算明确提示；复制保留完整原文。JsonEditor 保留 textarea 和显式应用，整体收起不丢稿，业务拒绝不清原始文本。具体预算与生命周期见组件 README 和前端设计系统规范。

真机触摸、软键盘与中文IME仍需单独验证。

## 错误、并发和权限

站内确认的 API 成功但刷新失败时，保留“操作已提交，但状态刷新失败”提示；同一次确认重试只刷新，避免再次批准或取消已提交操作。页面保存提交完成标记，`reloadConfirmedState` 统一包装刷新错误；切换对象或卸载后的旧刷新回调失效。

所有 mutation 显示服务端响应，成功后重新获取权威状态。草稿保存显式提交 expected_revision；本地未保存变更不能送审、发布或模拟。JSON 编辑器需要点击“应用本地配置”后再保存。审核与发布入口由权限提示控制，真正授权、摘要验证与 CAS 在后端执行。取消请求不直接将界面置为已取消。查询卸载时中止；SSE 按 Last-Event-ID 重连、按事件 ID 去重、内存仅保留最后 500 个事件。

后端、真实数据库、模型和数据源未就绪时会直接显示对应错误；单元测试中的 fetch 替身仅验证客户端边界，不代表真实集成完成。当前 JDM 的传递依赖 transition-hook 声明 React 16/17 peer，顶层 JDM 支持 React >=18；须以构建和浏览器测试确认项目兼容性。

开发代理默认指向 `http://127.0.0.1:8080`，可在 `web/.env.local` 使用 `VITE_API_TARGET` 覆盖。

## 资产更新与发布门禁

模型、MCP 和 Skill 目录的“详情 / 编辑”读取当前修订后才打开表单。编辑与启停都发送 `expected_revision`；服务端冲突会保留本地表单并显示错误。模型/MCP 密钥输入始终为空，留空保留原密钥，填写非空值才轮换。版本历史读取服务端不可变修订。资源目录、表单、请求协调与 API 分别位于 `features/resources/`。

策略创建时可配置固定样例及历史回放要求，创建后不提供临时降低门禁的入口。草稿的“检查门禁”页签可以运行固定样例、填入真实 simulation/replay 运行引用，并读取服务端逐项结论。必需项未通过、报告修订/摘要过期或缺少报告时，不能送审。审核拒绝要求填写原因，服务端推进新修订并清空原检查事实。

业务画布保留 8 个快捷入口，点击“添加节点”可搜索全部 16 个预设。JDM Editor 1.52 的 `hideLeftToolbar` 只隐藏导入栏，组件 palette 没有关闭属性；因此仅在 `.policy-business-canvas` 内隐藏 `.grl-dg__aside__menu`，不影响 RuleSet 的完整 JDM 菜单。升级 SDK 时需重新验证此局部适配与业务图往返。

## OpenAPI 请求契约与离线漂移检查

先在仓库根目录安装 Python 依赖（`.venv`），再在 `web/` 执行：

```sh
pnpm api:generate  # 从当前 FastAPI 源码导出 schema 并生成 TypeScript
pnpm api:check     # 离线重建并比较；发生漂移退出非零，不修改文件
pnpm typecheck    # 检查调用方与生成请求类型，包含编译期负例
```

`api:generate` 使用锁定的 `openapi-typescript`，输出 `openapi.json` 与 `src/api/generated/openapi.ts`，两者应一起提交。`scripts/export_openapi.py` 只构建 `create_app(...).openapi()`，不启动 lifespan、不连接 MySQL/Redis，也不读取 `.env`；运行脚本过滤子进程的 `AGENT_PLATFORM_*` 环境参数，并传入仅用于导出的占位设置。可通过 `OPENAPI_PYTHON` 指定已有依赖的 Python 解释器。生成与检查均不要求服务在 8080 启动，也不访问网络；安装依赖另需包源。

`src/api/requests.ts` 按生成的端点与 HTTP 方法派生请求体。Agent 建会话/发送/恢复、连接创建/修订/Doris 授权，以及策略创建、草稿保存、检查、模拟、送审、审核、拒绝、发布和回滚均使用这些类型。审核动作与请求体保持关联，不能将发布幂等键误作审核 CAS。

**边界**：生成的是静态 TypeScript 类型，不能代替运行时验证。部分后端响应仍只有 `JsonObject`，部分 bundle/JDM/用户 JSON 字段本身也没有具体结构；这些位置会生成 `unknown` 或字典，不能声称已具有完整响应类型。现有 Zod 响应解析与领域编辑器校验继续保留；自由 JSON 配置由后端校验，未知字段、数值范围、权限和业务状态仍以后端为准。剩余页面可逐步迁移请求 DTO；禁止为绕过生成错误使用类型断言。CI 或提交前执行 `api:check`、`typecheck`、测试，发现漂移应更新 schema/生成文件并修正调用方。

## 计划分析报告与会话清理

计划“运行历史”按页读取触发记录；报告入口要求 `read`、`edit`、`data.read`，只调用专用计划报告投影，展示来源触发、固定修订、最终结果、受控错误码及草稿引用。没有最终结果时也可读取已生成草稿。草稿链接定位普通策略页的指定变更，继续人工审核流程，不通过私有运行或会话接口绕过所有权。

会话“会话状态清理”仅在当前所有者的空闲会话上显示提交表单，要求执行权限、至少 5 字原因和不可逆确认。清理消息、事件、checkpoint/Store 内容，统一 Run 输入/结果、工具回执、审核与审计仍保留。POST 接受不等于完成；前端冻结发送与消息读取，专用状态接口每秒轮询、最多 30 次，超限或错误提供手动刷新。返回已清理状态才展示完成。终态 SSE 与执行器停写确认之间也采用相同频率和上限的权威重读，确认停写后自动刷新会话与持久消息。

## 按需加载与轻量动效

生产构建会将前端产物的内容指纹写入 `index.html`。登录页和工作台在打开时、标签页回到前台时，以及可见期间每隔 5 分钟，都会绕过缓存读取入口。发现不同的构建时，右上角会提示「前端已更新，请保存当前修改后刷新页面」。用户可以关闭提示，或点「刷新页面」重新加载当前地址。同一页面持续打开期间，重复检测到同一构建时不会再次弹出提示。离线或入口暂时不可用时，页面会在下次检查时重试。

`app/pages.ts` 集中声明业务页的懒加载边界；`App.tsx` 负责路由，`Layout.tsx` 在工作区内提供 Suspense 骨架，身份门和导航不会因页面代码加载被卸载。不要给工作区或表单增加路由动画 key，以免丢失草稿。画布的第三方 CSS 在 `features/policies/jdmSetup.ts` 引入，保持与画布一起加载。首次打开重型编辑器仍需下载第三方编辑器与 WASM。

`styles/motion.css` 使用 token 中的120/180/240ms时长统一反馈、浮层和通知。不新增动画依赖、不添加无限循环，不对模态祖先使用 transform/filter。减少动态效果时不播放新增入场动效，选中背景、文字和键盘轮廓保持可见。登录控件桌面36px，手机/粗指针44px；其余紧凑操作维持统一尺寸。

