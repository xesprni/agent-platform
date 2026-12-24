import { DebugOnly, DiagnosticText } from "../../components/DebugMode";
/** CLI 工作区。执行节点预设与租户已保存连接独立读取，切换身份丢弃旧状态。 */
import { cliConstraints } from "../../api/generated/cliConstraints";
import { RefreshCw } from "lucide-react";
import { useCallback, useState } from "react";
import { Link } from "react-router-dom";
import {
  Button,
  Disclosure,
  EmptyState,
  Feedback,
  IconButton,
  Loading,
  PageHeader,
  Pagination,
  Panel,
  WorkspaceFrame,
  useToast,
} from "../../components/ui";
import { useListPagination } from "../../hooks/usePagination";
import { useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { cliApi, type Preset, type Receipt } from "./api";
import { CliStatus } from "./CliStatus";
import { ConnectDialog } from "./ConnectDialog";
import { ConnectionRow } from "./ConnectionRow";
import "./cli.css";

export default function CliPage() {
  const { user, can } = useAuth();
  if (!user || !can("read") || !can("connections.manage"))
    return (
      <WorkspaceFrame header={<PageHeader title="Agent CLI 接入" />}>
        <p role="status">没有管理 CLI 连接的权限。</p>
      </WorkspaceFrame>
    );
  return (
    <Directory
      key={`${user.tenant_id}:${user.id}:${user.permissions.join(",")}`}
      editable={can("edit")}
    />
  );
}

function Directory({ editable }: { editable: boolean }) {
  const { can } = useAuth();
  const { page, pageSize, setPage, setPageSize } = useListPagination();
  const presets = useRequest(cliApi.presets);
  const saved = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        cliApi.connections(page * pageSize, pageSize, signal),
      [page, pageSize],
    ),
  );
  const [selectedCli, setSelected] = useState<Preset["cli"]>();
  const selected = presets.data?.find((item) => item.cli === selectedCli);
  const [receipt, setReceipt] = useState<Receipt>();
  const [epoch, setEpoch] = useState(0);
  const toast = useToast();
  function refresh() {
    setReceipt(undefined);
    setEpoch((current) => current + 1);
    presets.reload();
    saved.reload();
  }
  async function changed(result?: Receipt): Promise<void> {
    setSelected(undefined);
    setReceipt(result);
    if (result?.state === "available") toast.notify(result.guidance);
    if (result?.profile_id && page > 0) setPage(0);
    else {
      // 写入已有权威回执，重读失败时锁住旧行，只允许重试读取。
      await saved.reloadAsync().catch(() => undefined);
    }
  }
  return (
    <WorkspaceFrame
      className="agent-cli"
      header={
        <PageHeader
          title="Agent CLI 接入"
          description="检查 API 节点的隔离镜像，验证模型后创建私有草稿。运行时 Worker 会再次核对固定版本。"
          actions={
            <IconButton
              label="重新检测"
              disabled={saved.loading || presets.loading}
              onClick={refresh}
            >
              <RefreshCw aria-hidden="true" size={16} />
            </IconButton>
          }
        />
      }
    >
      {receipt && (
        <div className="cli-receipt" role="status">
          <div className="cli-controls">
            <CliStatus state={receipt.state} />
            <strong>
              {receipt.connection.name} · r{receipt.connection.revision}
            </strong>
            {receipt.profile_id && (
              <Link
                className="ui-button"
                to={`/agents/${encodeURIComponent(receipt.profile_id)}/edit`}
              >
                打开 Agent 草稿
              </Link>
            )}
          </div>
          <p>
            <DiagnosticText value={receipt.guidance} />
          </p>
          <DebugOnly>
            <Disclosure title="操作记录">
              <ol>
                {receipt.logs.map((line, index) => (
                  <li key={index}>{line}</li>
                ))}
              </ol>
            </Disclosure>
          </DebugOnly>
        </div>
      )}
      <Panel title="接入预设">
        <Disclosure title="如何准备执行环境">
          <p>
            请部署者在 API 与 Worker 节点以普通账号预装审核过的 Podman 镜像， 在{" "}
            <code>AGENT_PLATFORM_AGENT_CLI</code> 登记版本和镜像
            ID，并配置仅允许模型服务的出站网络。
            重启服务后重新检测。平台不会读取个人电脑上的 CLI 登录信息。
          </p>
        </Disclosure>
        {!editable && <p role="status">创建私有草稿还需要编辑权限。</p>}
        <Loading {...presets} retry={presets.reload} />
        {presets.data && !presets.loading && !presets.error && (
          <PresetList
            presets={presets.data}
            editable={editable}
            onSelect={(item) => setSelected(item.cli)}
          />
        )}
      </Panel>
      <Panel title="已保存的连接">
        {saved.data && saved.error ? (
          <div>
            <Feedback
              placement="inline"
              error={`连接列表刷新失败，以下为上次结果。${saved.error}`}
            />
            <Button onClick={saved.reload}>重试读取</Button>
          </div>
        ) : (
          <Loading {...saved} retry={saved.reload} />
        )}
        {saved.data && (
          <>
            {saved.data.items.length === 0 && !saved.loading && (
              <EmptyState
                title="暂无 CLI 连接"
                description="从接入预设中选择已安装的 CLI。"
              />
            )}
            {saved.data.items.map((item) => (
              <ConnectionRow
                key={`${item.id}:${item.revision}:${epoch}`}
                item={item}
                canRevoke={can("security.manage")}
                preset={presets.data?.find((preset) => preset.cli === item.cli)}
                locked={saved.loading || Boolean(saved.error)}
                initialHealth={
                  receipt?.connection.id === item.id &&
                  receipt.connection.revision === item.revision
                    ? receipt
                    : undefined
                }
                onChange={changed}
              />
            ))}
            <Pagination
              total={saved.data.total}
              page={page}
              pageSize={pageSize}
              onChange={setPage}
              onPageSizeChange={setPageSize}
            />
          </>
        )}
      </Panel>
      {selected && (
        <ConnectDialog
          key={JSON.stringify([
            selected.cli,
            selected.version,
            selected.device_available,
          ])}
          cli={selected.cli}
          preset={selected}
          onClose={() => setSelected(undefined)}
          onSaved={changed}
        />
      )}
    </WorkspaceFrame>
  );
}

interface PresetListProps {
  presets: Preset[];
  editable: boolean;
  onSelect: (item: Preset) => void;
}

function PresetList({ presets, editable, onSelect }: PresetListProps) {
  return cliConstraints.regions.map((region) => {
    const items = presets.filter((item) => item.region === region);
    if (!items.length) return null;
    return (
      <section key={region} aria-label={region}>
        <h3 className="cli-region">{region}</h3>
        <div className="cli-presets">
          {items.map((item) => (
            <article
              key={item.cli}
              className="cli-preset"
              aria-label={item.name}
            >
              <div className="cli-heading">
                <strong>{item.name}</strong>
                <CliStatus state={item.state} />
              </div>
              <code>
                {item.executable}
                {item.version && ` · ${item.version}`}
              </code>
              {item.supported_versions.length > 0 && (
                <small>支持版本 {item.supported_versions.join("、")}</small>
              )}
              <small>
                {item.device_available && item.state === "installed"
                  ? "API Key · 官方设备码"
                  : item.guidance}
              </small>
              <small>{item.login_hint}</small>
              {item.connectable ? (
                <Button
                  disabled={
                    !editable || !item.version || item.state !== "installed"
                  }
                  onClick={() => onSelect(item)}
                >
                  快速接入
                </Button>
              ) : (
                <span className="muted">仅检测</span>
              )}
            </article>
          ))}
        </div>
      </section>
    );
  });
}
