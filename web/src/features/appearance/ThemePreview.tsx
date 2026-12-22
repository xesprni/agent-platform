/** 用本地示例还原真实工作区中的导航、主要动作和策略目录，不触发业务请求。 */
import {
  Activity,
  MessageSquare,
  GitBranch,
  Menu,
  Monitor,
  Moon,
  PanelLeft,
  Plus,
  ShieldCheck,
  Sun,
} from "lucide-react";
import { ProductBrand } from "../../app/branding";
import { appearancePalettes, paletteStyle } from "../../theme/appearanceTokens";
import type { ResolvedTheme, ThemePreferences } from "../../theme/preferences";

const examples = [
  { name: "设备风险识别", status: "已发布", published: true },
  { name: "交易频次监控", status: "已发布", published: true },
  { name: "登录行为检测", status: "草稿", published: false },
];

interface ThemePreviewProps {
  draft: ThemePreferences;
  mode: ResolvedTheme;
}

/** 预览局部覆盖亮暗和配色；保存成功之前不改变工作区根节点。 */
export function ThemePreview({ draft, mode }: ThemePreviewProps) {
  const ModeIcon = mode === "dark" ? Moon : Sun;
  return (
    <section
      className="appearance-preview-panel"
      aria-labelledby="appearance-preview-title"
      id="appearance-example"
      tabIndex={-1}
    >
      <div className="appearance-preview-heading">
        <h2 id="appearance-preview-title">
          <Monitor size={17} aria-hidden="true" />
          工作台预览
        </h2>
        <span>{appearancePalettes[draft.palette].label}</span>
      </div>
      <div
        className={`appearance-preview${mode === "dark" ? " dark" : ""}`}
        data-theme={mode}
        data-font-size={draft.font_size}
        data-density={draft.density}
        data-layout={draft.layout}
        style={paletteStyle(draft.palette, mode)}
      >
        <div className="appearance-preview-top">
          <PanelLeft size={15} aria-hidden="true" />
          <ShieldCheck size={16} aria-hidden="true" />
          <strong>{ProductBrand.NAME}</strong>
          <ModeIcon
            size={15}
            aria-label={mode === "dark" ? "深色模式" : "浅色模式"}
          />
        </div>
        <div className="appearance-preview-workspace">
          {draft.layout !== "wide" && (
            <div
              className={`appearance-preview-nav${draft.layout === "floating" ? " appearance-preview-nav--floating" : ""}`}
              aria-label={
                draft.layout === "floating" ? "悬浮示例侧栏" : "示例侧栏"
              }
            >
              <span>
                <GitBranch size={15} aria-hidden="true" />
                Workflow
              </span>
              <span>
                <MessageSquare size={15} aria-hidden="true" />
                Chat 聊天
              </span>
              <span>
                <Activity size={15} aria-hidden="true" />
                运行与Trace
              </span>
            </div>
          )}
          <div className="appearance-preview-content">
            <div className="appearance-preview-toolbar">
              <strong>Workflow</strong>
              <span>
                <Plus size={12} aria-hidden="true" />
                新建 Workflow
              </span>
            </div>
            <div className="appearance-preview-labels">
              <span>流程名称</span>
              <span>状态</span>
            </div>
            <ul className="appearance-records" aria-label="示例策略">
              {examples.map(({ name, status, published }) => (
                <li key={name}>
                  <span>{name}</span>
                  <span data-published={published || undefined}>{status}</span>
                </li>
              ))}
            </ul>
          </div>
        </div>
        <div className="appearance-preview-key" aria-label="当前配色用途">
          <span>
            <i />
            主要操作
          </span>
          <span>
            <i />
            辅助强调
          </span>
          <span>
            <i />
            选中背景
          </span>
        </div>
      </div>
      <a className="appearance-jump" href="#appearance-settings">
        <Menu size={15} aria-hidden="true" />
        返回设置
      </a>
    </section>
  );
}
