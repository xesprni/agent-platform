/** 展示签名清单及已落盘进度。更新需要显式确认版本和完整镜像摘要。 */
import { useState } from "react";
import { useAuth } from "../auth/AuthProvider";
import {
  Button,
  PageHeader,
  Panel,
  WorkspaceFrame,
  Loading,
  Feedback,
  MetadataList,
  ConfirmationDialog,
} from "../../components/ui";
import { phaseLabels, inProgress } from "./api";
import { useUpdates } from "./useUpdates";
import "./maintenance.css";

export default function UpdatesPage() {
  const { can } = useAuth();
  if (!can("security.manage"))
    return <p role="status">仅安全管理员可以管理系统更新。</p>;
  return <UpdatePanel />;
}
function UpdatePanel() {
  const { status, checked, pending, error, watch, read, apply } = useUpdates();
  const [confirm, setConfirm] = useState(false);
  const progress = status?.progress;
  const available =
    !!checked?.available &&
    !!checked.progress &&
    checked.progress.generation === progress?.generation &&
    !watch &&
    !pending &&
    !error &&
    !progress.manual_recovery &&
    !inProgress(progress);
  return (
    <WorkspaceFrame
      header={
        <PageHeader
          title="系统更新"
          description="仅在你检查或确认安装时访问更新服务。"
          actions={
            <Button disabled={pending} onClick={() => void read(false)}>
              刷新状态
            </Button>
          }
        />
      }
    >
      <div className="update-panels">
        <Feedback error={error} placement="inline" />
        {!status && <Loading loading={pending} />}
        {status && (
          <Panel
            title={`当前版本 ${status.current}`}
            actions={
              <Button
                variant="primary"
                disabled={!status.server_configured || watch || pending}
                onClick={() => void read(true)}
              >
                {pending && !watch ? "正在检查…" : "检查更新"}
              </Button>
            }
          >
            <MetadataList
              items={[
                {
                  label: "更新服务",
                  value: status.server_configured
                    ? "已配置"
                    : "尚未配置地址、公钥或镜像仓库",
                },
                {
                  label: "更新执行器",
                  value: progress?.manual_recovery
                    ? "自动安装已锁定，需管理员手动核验"
                    : progress
                      ? "已连接"
                      : status.executor_configured
                        ? "暂时无法连接，请核验状态"
                        : "尚未配置",
                },
              ]}
            />
          </Panel>
        )}
        {checked && (
          <Panel
            title={
              checked.available
                ? `可更新至 ${checked.release.version}`
                : "已是最新版本"
            }
            actions={
              checked.available && (
                <Button
                  variant="primary"
                  disabled={!available}
                  onClick={() => setConfirm(true)}
                >
                  一键更新
                </Button>
              )
            }
          >
            <p>
              发布于 {checked.release.published} ·{" "}
              {checked.release.security_required
                ? "重要安全更新，请尽快安装"
                : "常规更新"}
            </p>
            <p className="update-notes">{checked.release.changelog}</p>
            <ConfirmationDialog
              open={confirm}
              contextKey={JSON.stringify([
                checked.release.image,
                checked.release.version,
                checked.progress?.generation,
              ])}
              title={`确认更新至 ${checked.release.version}？`}
              description="安装会重启应用，可能暂时中断服务。请先完成数据库备份并暂停任务。自动恢复只切换镜像，无法撤销数据库变更。"
              confirmLabel="确认安装"
              confirmDisabled={!available}
              onClose={() => setConfirm(false)}
              onConfirm={apply}
            >
              <div className="update-notes">
                目标镜像 <code>{checked.release.image}</code>
              </div>
            </ConfirmationDialog>
          </Panel>
        )}
        {watch && (!progress || error) && (
          <p role="status">正在重新连接，请勿重复安装。</p>
        )}
        {progress && progress.phase !== "idle" && (
          <Panel title="安装进度">
            <p role="status">
              {progress.target} · {phaseLabels[progress.phase]}
            </p>
            <ol>
              {progress.events.map((event, index) => (
                <li key={index}>{event}</li>
              ))}
            </ol>
          </Panel>
        )}
      </div>
    </WorkspaceFrame>
  );
}
