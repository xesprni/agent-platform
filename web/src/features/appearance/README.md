# 个人主题管理

在「个人设置 → 主题管理」打开 `/settings/theme`。选择经典单色或组合配色，调整明暗模式、界面字号、桌面导航和内容密度，在工作台示例中查看效果后点击「保存主题」。点击「恢复默认」将草稿设为跟随系统、琥珀橙、标准字号、展开侧栏、紧凑密度，保存后生效。顶栏的明暗模式和桌面侧栏开关直接更新账号设置。

## 页面与数据流

- `ThemePage` 组织设置、预览与保存。`useThemeDraft` 只维护当前页改动的字段，按字段检测其他位置已保存的修改。
- 身份验证完成后，`AccountThemeProvider` 请求 `GET /admin/riskcenter/auth/me/theme`，由服务端确定租户和账号。提交通过同路径的 PUT 发送完整设置和上次读取的修订。其他设备在登录或刷新时读取已保存的值，浏览器内同账号的其他标签收到新修订通知后重新读取。
- 读取失败或写入结果不明时，页面保留草稿并提供「重新读取」。其他设备先保存会返回 409。重新读取后，独立字段可直接合并，同一字段有不同选择时需在页面核对。切换账号会卸载旧请求和草稿。
- `src/theme/appearanceTokens.ts` 同时为预览、全局语义色和 JDM 提供调色值。成功、警告和失败各自使用固定语义。可选值及恢复默认值由 OpenAPI 生成。认证前的旧浏览器明暗偏好只用于匿名页面。

在 `web/` 运行 `npm test -- src/theme src/features/appearance src/app/Layout.test.tsx src/app/AppRoutes.test.tsx` 验证显示偏好、预览、导航与账号切换。后端字段、数据库升级及接口验证见[身份模块](../../../../src/agent_platform/modules/identity/README.md)。
