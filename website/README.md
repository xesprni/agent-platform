# 健豪企业咨询有限公司官网

本目录独立构建静态官网，版本 **1.0.1** 对应 `agent-platform 1.0.1`。四个场景各有桌面、移动端的明暗两套实录。视频来自本机隔离平台的生产构建，使用示例数据，不含音轨。首页的盾牌、服务器和报表图形用于说明概念。

## 运行和验收

在仓库根目录执行。需要 Node.js 22.13 或以上、pnpm 10 或以上。预览与构建均不依赖业务服务。

```sh
pnpm --dir website install --frozen-lockfile
pnpm --dir website build
pnpm --dir website preview
```

打开 `http://127.0.0.1:4173/jianhao/`。可用 `PORT` 指定 1 到 65535 的空闲端口。改动后重新构建再刷新。也可以直接打开 `website/dist/index.html`。构建使用相对地址与经典脚本，兼容本地文件协议。每次构建都会清空 `dist/`，只复制静态标记和清单内素材。

```sh
pnpm --dir website format:check
pnpm --dir website lint
pnpm --dir website typecheck
pnpm --dir website build
pnpm --dir website audit
pnpm --dir website verify:media
pnpm --dir website verify:tools
pnpm --dir website verify
```

- 验收需要本机安装的 Google Chrome、FFmpeg（含 libx264）、ffprobe、Python 3.9 以上和 Pillow。审计需要可访问依赖源。
- `verify:media` 检查版本、场景、端型、主题、真实文件、构建副本和未登记资源。同时验证轨道、分辨率、时长、步骤起点、视频解码与图片帧。错误返回非零，支持 Python 优化模式。
- `verify:tools` 用独立本地服务检查端口、请求方法、重定向、分段请求和符号链接越界，再以空白页脚本异常检查浏览器与帧目录释放。刻意构造的拒绝请求与正常页面验收分开统计。
- `verify` 以本机 Chrome 检查生产构建的子路径和本地文件。桌面 1440×960、移动模拟 390×844 各检查浅色与深色，另测系统主题变化、存储禁用、跨标签同步、键盘、窄屏、咨询单和 WCAG 对比度。网络只允许预览服务的完整来源或当前本地构建目录。剪贴板使用测试替身。
- 播放测试加载构建目录中的 16 条视频，检查章节定位、主题切源、减少动态、离屏暂停和按需预览。在系统临时目录的独立副本中移走并恢复真实文件，验证主播放器和弹窗分别重试。换源取消的 MP4 请求单列统计，对应媒体均须实际播放成功。另在未强制焦点的 Chrome 中切签，检查主视频及放大预览在后台暂停。
- 本轮全页截图与 `results.json` 写在 `website/.evidence/phase3/`，文件名为 `desktop-light.png`、`desktop-dark.png`、`mobile-light.png`、`mobile-dark.png`。播放器截图另带场景前缀。可以设置 `WEBSITE_EVIDENCE_DIR` 指向独立证据目录，复验覆盖同名结果。历史证据、临时帧和待审文件均在构建目录之外，均不纳入版本控制。

## 代码与业务边界

- `index.html` 在加载样式前同步确定主题。`src/components/useTheme.ts` 维护跟随系统、浅色、深色三种偏好，存储不可用时退回当前页面内存。`src/styles/theme.css` 定义颜色与控件对比度，`src/components/ui/` 封装交互控件。
- `src/main.tsx` 装配品牌、场景、能力、生态和咨询区。`src/features/consultation/` 仅在本机按选择生成文本，支持下载或复制。下载地址在 5 秒后释放。复制被拒时可改用下载，未接入线上收件服务。
- `src/features/demos/catalog.json` 同时提供前端流程与采集路径。周报为手工输入的本机模型对话，确认后仍需人工传阅。助手团队在主页邀请财务，随后打开提前发起的简报任务并恢复真实待确认运行。知识库展示已索引的本机 OpenViking 文档。系统更新使用本机签名样例 `1.0.2-demo.1`，止于摘要二次确认，不安装。私有部署时，使用外部模型仍会向服务商发送请求内容。
- `Demos.tsx` 按场景、视口（宽度不超过 760px 为移动端）和当前解析主题选取一条记录。缺失时仅显示流程和录制计划。`Player.tsx` 提供静音视频、进度定位、放大、独立打开与下载。`usePlayback.ts` 管理媒体事件和可见性，减少动态时保留首帧并允许手动播放。进度仅按场景保存在内存中，切源后按新片长限制位置。弹窗失败独立重试，减少动态时动图也需手动播放。

## 重新采集实录

先在隔离的本机测试实例核对真实版本、页面路径、主题标志、授权和脱敏数据。仅允许回环地址，前端及接口使用同源代理。禁止连接生产或使用客户凭据。以下为操作示例，端口按实际环境替换。

```sh
pnpm --dir website demos --base-url http://127.0.0.1:8000/ --scene report --device desktop --theme light --seconds 30
```

1. 可选场景为 `report`、`team`、`knowledge`、`update`。端型为 `desktop` 或 `mobile`，主题为 `light` 或 `dark`，时长为 3 至 120 整秒。确认实际页面路径与清单一致，页面根元素的 `data-theme` 应为所选主题。
2. 在 Chrome 内手动登录，切到目标页面和主题。确认无敏感内容后，在交互终端输入核验过的版本号 `1.0.1`，保持目标页可见并实际操作。脚本不录登录过程。人工确认版本不能替代核验部署产物。会话总计限时 10 分钟。
3. `scripts/render.mjs` 先校验同源 `health/ready` 的版本头，再以每秒最多 12 次采样实际画面，用时间戳合成静音 MP4 和第一帧 JPG，写入 `.recordings/` 独立待审目录。桌面为 1440×810，移动模拟为 390×720，像素比均为 1。自动化复录可在 `withSession` 内登录后调用 `capture(session, config, guide)`，异步函数 `guide(mark)` 通过真实控件操作页面并在后三章开始时分别调用一次 `mark()`。同源请求只观察来源，不改写响应。脚本异常、越界或手动中断时检查终端提示，修正后重新开始。每次只清除自己的 `.frames/` 临时子目录。
4. 逐帧复查脱敏、中文可读性、主题、真实交互和页面边界。审核通过后才可将对应文件放入 `public/demos/`，并写入相应场景的 `recordings`。文件名仅使用英数字、短横线和下划线。视频可用 MP4 或 WebM。本版用 cwebp 转码第一帧并以 img2webp 打包同一录像中约 4 秒、每秒 3 帧的片段。首帧封面必填，可选 `animation` 仅允许从同次实录导出的 GIF 或动画 WebP。尺寸使用实际像素，`starts` 为四个步骤从零开始、严格递增且小于片长的秒数。
5. 以下字段只说明格式。发布前 16 个组合须全部登记，不跨主题或端型回退。登记后重新执行所有检查并逐一检查独立打开、下载与流程对应关系。

```json
{
  "recordings": {
    "desktop": {
      "light": {
        "src": "report-desktop-light.mp4",
        "poster": "report-desktop-light.webp",
        "animation": "report-desktop-light-loop.webp",
        "width": 1440,
        "height": 810,
        "starts": [0, 5, 12, 20]
      }
    }
  }
}
```

## 静态托管

仅复制 `website/dist/` 的内容并保留相对目录结构。子路径入口须保留尾斜杠，例如把 `/jianhao` 以 308 重定向到 `/jianhao/` 并保留查询参数，确保相对资源定位正确。启用 HTTPS，正确配置脚本、样式、图标和媒体的 MIME 类型及视频范围请求。无内容哈希的资源建议每次重新验证缓存。

建议配置以下响应头。CSP 中的占位值要换成构建后首个内联脚本正文的 SHA-256 Base64，包含原始空白。每次改变脚本或 HTML 格式均需重新计算。样式属性用于播放器尺寸和进度。预览服务只供本机验收，不代替托管配置。

```text
X-Content-Type-Options: nosniff
Referrer-Policy: no-referrer
Content-Security-Policy: default-src 'self'; script-src 'self' 'sha256-<实际摘要>'; style-src 'self' 'unsafe-inline'; img-src 'self'; media-src 'self'; connect-src 'none'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'none'
```

在仓库根目录计算首绘脚本摘要。

```sh
node -e 'const html=require("node:fs").readFileSync("website/dist/index.html","utf8"); console.log(require("node:crypto").createHash("sha256").update(html.split("<script>")[1].split("</script>")[0]).digest("base64"))'
```
