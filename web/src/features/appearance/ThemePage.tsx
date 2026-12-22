/** 本人工作区外观设置入口。预览只使用草稿，取得保存回执后才清除本地修改。 */
import { Eye, RotateCcw } from "lucide-react";
import {
  Button,
  Feedback,
  PageHeader,
  Skeleton,
  WorkspaceFrame,
  useToast,
} from "../../components/ui";
import { UnsavedChangesGuard } from "../../components/overlay/UnsavedChangesGuard";
import { useTheme } from "../../theme/ThemeProvider";
import { ThemeDefaults } from "../../theme/preferences";
import { ThemeOptions } from "./ThemeOptions";
import { ThemePreview } from "./ThemePreview";
import { useThemeDraft } from "./useThemeDraft";
import { fieldLabels, preferenceLabel } from "./options";
import "./appearance.css";

/** 同一字段的并发修改先由操作者核对，保存使用渲染时的修订号防止读写间再次覆盖。 */
export function ThemePage() {
  const {
    preferences,
    systemTheme,
    status,
    error,
    revision,
    savePreferences,
    reload,
  } = useTheme();
  const { draft, dirty, atDefaults, conflicts, update, resolve, clear } =
    useThemeDraft(preferences);
  const toast = useToast();
  const busy = status === "loading" || status === "saving";
  const needsReload = status === "conflict" || status === "error";
  const canSave = dirty && !conflicts.length && status === "ready";
  const previewMode = draft.mode === "system" ? systemTheme : draft.mode;

  async function save() {
    if (!canSave) return;
    if (await savePreferences(draft, revision)) {
      clear();
      toast.notify("主题设置已保存");
    }
  }

  return (
    <WorkspaceFrame
      className="appearance-page"
      header={
        <PageHeader
          title="主题管理"
          description="自定义个人工作台外观，保存后应用到当前账号。"
        />
      }
      footer={
        <>
          <span className="appearance-save-state" role="status">
            {dirty && "有未保存的修改"}
          </span>
          <Button
            variant="quiet"
            icon={<RotateCcw size={15} aria-hidden="true" />}
            disabled={busy || atDefaults}
            onClick={() => update(ThemeDefaults.preferences)}
          >
            恢复默认
          </Button>
          <Button
            variant="primary"
            disabled={!canSave}
            loading={status === "saving"}
            onClick={() => void save()}
          >
            保存主题
          </Button>
        </>
      }
    >
      <UnsavedChangesGuard
        dirty={dirty}
        resourceKey="theme"
        resourceName="主题设置"
      />
      {status === "loading" && <Skeleton label="正在读取主题设置…" />}
      {needsReload && (
        <div className="appearance-notice">
          <Feedback
            placement="inline"
            error={error || "无法确认最新主题设置，请重新读取。"}
          />
          <div className="actions">
            <Button onClick={reload}>重新读取</Button>
            {dirty && <span>草稿已保留，读取后可继续核对。</span>}
          </div>
        </div>
      )}
      {status === "ready" && conflicts.length > 0 && (
        <div className="appearance-notice" role="alert">
          <p>
            {conflicts.map((key) => fieldLabels[key]).join("、")}
            已有更新，请选择这些字段要使用的值。
          </p>
          <ul className="appearance-conflicts">
            {conflicts.map((key) => (
              <li key={key}>
                <strong>{fieldLabels[key]}</strong>
                <span>我的选择 · {preferenceLabel(key, draft)}</span>
                <span>最新值 · {preferenceLabel(key, preferences)}</span>
              </li>
            ))}
          </ul>
          <div className="actions">
            <Button onClick={() => resolve(false)}>采用最新值</Button>
            <Button onClick={() => resolve(true)}>保留我的选择</Button>
          </div>
        </div>
      )}
      <div className="appearance-body">
        <a className="appearance-jump" href="#appearance-example">
          <Eye size={15} aria-hidden="true" />
          查看预览
        </a>
        <ThemeOptions
          value={draft}
          mode={previewMode}
          onChange={update}
          disabled={busy}
        />
        <ThemePreview draft={draft} mode={previewMode} />
      </div>
    </WorkspaceFrame>
  );
}
