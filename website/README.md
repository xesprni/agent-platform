# 健豪企业咨询有限公司官网

这是独立的中文静态站点，面向希望自动生成经营周报、安排跨部门复核和私有部署的中小企业。运行和打包都不需要管理台、平台 API、外部 CDN 或字体服务。

## 本地使用

以下命令在仓库根目录执行。本机使用 Node.js 22.22.2、pnpm 10.33.0。锁文件固定依赖，已提交的六个 WebP 可直接用于构建。

```sh
pnpm --dir website install --frozen-lockfile
pnpm --dir website build
pnpm --dir website preview
```

访问 [本机预览页](http://127.0.0.1:4173/jianhao/)，端口冲突时可设置环境变量 `PORT`。修改源码后重新构建并刷新。也可直接双击 `website/dist/index.html`。部署时复制整个 `dist/`，保留相对目录关系。子目录地址应以斜杠结尾。采用 esbuild 输出经典脚本，避免 Chrome 对本地文件模块的跨源限制。

页面图标使用相对路径。独立打开图片时浏览器可能额外请求域名根目录的 `/favicon.ico`。预览服务将此请求映射到构建内的同名图标，正式子路径托管沿用宿主站点的根图标即可。预览服务只监听回环地址。

## 代码与内容

- `src/main.tsx` 装配导航、首屏、演示、能力说明、兼容范围和咨询区。参考 [Orca Bots](https://orca.dev/bots) 以具体任务引入操作台、呈现协同和交接的叙事节奏。品牌标记、助手、图表和说明插图均在本项目内绘制。图标来自随包打入的 Lucide。
- `src/components/` 管理品牌、能力与通用控件。按项目的 shadcn/ui Button 契约裁剪独立控件，沿用项目系统字体和明暗语义配色。手机端重排表单和操作台。
- `src/features/demos/scenes.ts` 定义时间段、步骤和场景收益。三种画面共用 `Frame`，输入为场景和秒数。播放时 `usePlayback` 使用浏览器动画时钟，离开可视区域暂停，卸载时取消帧回调并断开监听。键盘左右键、Home 和 End 切换页签。拖动进度条会暂停，减弱动态偏好下初始显示交付状态，可主动重播。点击“查看动图”才加载对应尺寸的循环 WebP，关闭时释放引用，加载失败会给出文件检查提示。
- `src/features/consultation/` 只在当前页面内存中保存选项和需求，刷新后清空。用户可下载带沟通清单的 UTF-8 文本或复制给已有联系人。剪贴板不可用时可改用下载。网站没有提交接口，不会代发。
- `public/` 存放品牌和可独立查看的动图，`scripts/` 包含构建、预览、录制与检查入口。构建、取帧缓存和本地验收证据分别写入 `dist/`、`.frames/`、`.evidence/`，均不提交。

### 示例和部署边界

所有业务数字、指针点击、任务分配、审批和消息回执都是合成演示。实际报表和通知需配置数据源、审批和投递渠道。多助手看板与开放 A2A 跨系统协作是方案示意。本站不连接或操作任何实际平台。

按 [项目说明](../README.md)、[CLI 使用指南](../docs/agent-cli.md)、[应用库说明](../sql/README.md) 和 [项目架构](../docs/project-architecture.md) 校对。应用库按配置选用 MySQL 或 SQL Server。自动迁移需要权限和启用配置，升级前需备份。管理员与普通账号分权，细粒度角色需评估。容器隔离依赖受控的执行环境和网络出口，调用第三方模型会发送请求内容。

当前 CLI 需获准镜像。API Key 与本人设备码是两个认证选项，后者仅用于获准的 Codex。CLI 更新需人工确认，预检与实际提交分开。国产 CLI、平台签名升级和异常自动回滚均按规划说明。后续变更这些描述前应按所部署版本重新核实。

## 重制动图

需要本机 Google Chrome、可用中文系统字体和 libwebp 的 `img2webp`（本次用 1.6.0）。录制程序通过 Playwright Core 选择系统 Chrome，不下载 Chromium。使用 macOS 的 PingFang SC 录制。不同系统字体、Chrome 栅格化和编码器版本可能改变字形、编码帧数与文件大小。

```sh
pnpm --dir website demos --proof
pnpm --dir website demos
pnpm --dir website build
```

第一条命令仅取各阶段关键帧，供检查排版。第二条会覆盖 `public/demos/` 下的素材。若只改动一个构图，可以用 `SCENE=report-mobile pnpm --dir website demos`。脚本依次以 1080×520 和 360×420 两套布局录制，像素倍率为 1.6 和 2。以每秒 20 次采样同步渲染，检查内容边界，再无损编码为无限循环 WebP。相同帧可合并并保留时长。每次只处理一个文件，单次编码超时为 240 秒。溢出会报出场景名和帧号，修正样式后重制该文件。

| 场景     | 桌面 1728×832                    | 手机 720×840                                | 时长  | 关键画面                                             |
| -------- | -------------------------------- | ------------------------------------------- | ----- | ---------------------------------------------------- |
| 企业报表 | [周报](public/demos/report.webp) | [手机周报](public/demos/report-mobile.webp) | 15 秒 | 周一取数、周四下滑、图表、负责人确认、管理层收到     |
| 多助手   | [协作](public/demos/team.webp)   | [手机协作](public/demos/team-mobile.webp)   | 15 秒 | 总控拆分、并行进度、财务和合规交接、简报交付         |
| 私有部署 | [升级](public/demos/update.webp) | [手机升级](public/demos/update-mobile.webp) | 18 秒 | 应用库、容器、认证、CLI 验版、平台签名与自动回滚规划 |

## 可复现验收

素材解码需要 Python 3 和支持动画 WebP 的 Pillow（本次用 11.3.0）。网页构建和访问不需要 Python。运行前确保已完成构建。

```sh
pnpm --dir website audit
pnpm --dir website format:check
pnpm --dir website lint
pnpm --dir website typecheck
pnpm --dir website build
pnpm --dir website verify:media
pnpm --dir website verify
```

`verify:media` 比较源文件与构建副本，逐帧检查分辨率、时间、循环，并把元数据和关键帧写入 `.evidence/media/`。文件名末尾数字为毫秒。

`verify` 在回环地址的随机端口启动生产预览，结束时关闭。系统 Chrome 以无头方式测试 1440×960 桌面和 390×844 触摸视口下的子路径和本地文件。覆盖暂停、进度、键盘、重播、动图弹窗、独立 WebP 播放、移动导航、咨询单下载和剪贴板成功及拒绝分支。剪贴板用测试替身以保护现有内容。另查深色与减弱动态偏好下 320 至 1440 像素宽的布局。检查异常、非本地请求、HTTP 错误和溢出，失败时报错退出。

阅读 `.evidence/chrome/results.json` 和同目录截图，逐项核对中文、图表和焦点。以 `http-390-report-full.png` 为例，文件名包含访问模式、宽度、场景和截图类型。独立文件截图以 `standalone-` 开头。移动视口为本机 Chrome 模拟，不能替代实体手机、第三方浏览器或业务后台联调。
