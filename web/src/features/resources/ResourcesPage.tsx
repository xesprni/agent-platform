import { useActionQueryFeedback } from "../resource-management/useActionQueryFeedback";
import "../resource-management/directory-tables.css";
/** 资源目录聚焦对象、状态与分页，创建和完整编辑使用可深链的任务页。 */
import {
  DataTable,
  IconButton,
  Loading,
  PageHeader,
  Pagination,
  Panel,
  RowActions,
  Status,
  WorkspaceFrame,
} from "../../components/ui";
import { EllipsisText } from "../../components/EllipsisText";
import { RefreshCw } from "lucide-react";
import { Link, useNavigate, useLocation } from "react-router-dom";
import { withReturnTo } from "../../hooks/useListLocation";
import { useAuth } from "../auth/AuthProvider";
import {
  resourceDirectoryLabels,
  resourceLabels,
  type Asset,
  type ResourceKind,
} from "./types";
import {
  ModelProviderDirectory,
  useModelProviderCatalog,
} from "./ModelProviderDirectory";
import { protocolLabels, savedPreset } from "./modelProviders";
import { useResources } from "./useResources";
import { ResourceStateToggle } from "./ResourceStateToggle";
import { ResourceOperations } from "./ResourceOperations";
import { CustomMcpConnection, DefaultMcpConnection } from "./McpConnection";
import { ResourceFormLabels } from "./constants";
import "./resources.css";

export type { ResourceKind } from "./types";

export function ResourcesPage({ kind }: { kind: ResourceKind }) {
  const auth = useAuth();
  if (!auth.can("read")) return <p role="status">当前账号无读取资源的权限。</p>;
  const key = `${auth.user?.tenant_id}:${auth.user?.id}:${auth.user?.permissions.join(",")}:${kind}`;
  if (kind === "model-connections") return <ModelDirectory key={key} />;
  return <ResourceDirectory key={key} kind={kind} />;
}

function ModelDirectory() {
  const catalog = useModelProviderCatalog();
  return <ResourceDirectory kind="model-connections" catalog={catalog} />;
}

function ResourceDirectory({
  kind,
  catalog,
}: {
  kind: ResourceKind;
  catalog?: ReturnType<typeof useModelProviderCatalog>;
}) {
  const state = useResources(kind);
  const { readError, reloadForAction, refresh } = useActionQueryFeedback(
    state.query,
  );
  const auth = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  const source = `${location.pathname}${location.search}`;
  const editable = auth.can(kind === "skills" ? "edit" : "connections.manage");
  const defaultMcp =
    kind === "mcp-connections" ? state.query.data?.default_mcp : undefined;
  const showPagination = !defaultMcp || Boolean(state.query.data?.total);
  const href = (asset: Asset) =>
    withReturnTo(`/${kind}/${encodeURIComponent(asset.id)}`, source);
  const reloadAll = catalog
    ? async () => {
        await reloadForAction();
        catalog.reload();
      }
    : reloadForAction;
  const toggle = (asset: Asset, actionButton = false) => (
    <ResourceStateToggle
      key={`state:${asset.id}:${asset.revision}:${asset.enabled}`}
      kind={kind}
      asset={asset}
      editable={editable}
      reload={reloadAll}
      actionButton={actionButton}
    />
  );
  const operations = (asset: Asset) => (
    <ResourceOperations
      onHistory={() =>
        navigate(
          withReturnTo(
            `/${kind}/${encodeURIComponent(asset.id)}?view=history`,
            source,
          ),
        )
      }
      key={`actions:${asset.id}:${asset.revision}:${asset.enabled}`}
      kind={kind}
      asset={asset}
      editable={editable}
      reload={reloadAll}
      presentation="inline"
    />
  );
  return (
    <WorkspaceFrame
      label={`${resourceDirectoryLabels[kind]}工作区`}
      header={
        <PageHeader
          title={resourceLabels[kind]}
          description={
            catalog
              ? "按厂商创建模型连接，管理凭据并测试指定模型。"
              : kind === "mcp-connections"
                ? "测试连接成功后，可在对应的连接中查看工具和输入参数。"
                : "管理资源配置、启停状态与修订。"
          }
          actions={
            editable && (
              <Link
                className={
                  defaultMcp
                    ? "ui-button ui-button--secondary"
                    : "ui-button ui-button--primary"
                }
                to={withReturnTo(`/${kind}/new`, source)}
              >
                {ResourceFormLabels.createActions[kind]}
              </Link>
            )
          }
        />
      }
      toolbar={
        <div className="resource-directory-toolbar">
          {!editable && (
            <p className="muted">当前账号可查看资源，无编辑权限。</p>
          )}
          <IconButton
            label="刷新列表"
            onClick={() => {
              refresh();
              catalog?.reload();
            }}
          >
            <RefreshCw size={16} aria-hidden="true" />
          </IconButton>
        </div>
      }
      footer={
        showPagination &&
        state.query.data && (
          <Pagination
            page={state.page}
            pageSize={state.pageSize}
            pageSizeOptions={state.pageSizeOptions}
            onPageSizeChange={state.setPageSize}
            total={state.query.data.total}
            onChange={state.setPage}
          />
        )
      }
    >
      {catalog && (
        <ModelProviderDirectory
          presets={catalog.error ? [] : (catalog.data?.items ?? [])}
          source={source}
          editable={editable}
          error={catalog.error}
          loading={catalog.loading}
          retry={catalog.reload}
        />
      )}
      <Panel className="directory-panel">
        {catalog && <h2 className="model-connections-heading">已创建连接</h2>}
        <Loading
          {...state.query}
          error={readError}
          empty={!defaultMcp && !state.query.data?.items.length}
          retry={refresh}
        />
        {/* 刷新期间保留已有列表数据，避免默认连接因 loading/readError 短暂消失。 */}
        {defaultMcp && state.query.data && (
          <DefaultMcpConnection key={defaultMcp} name={defaultMcp} />
        )}
        {kind === "mcp-connections" &&
          state.query.data?.items.map((asset) => (
            <CustomMcpConnection
              key={asset.id}
              asset={asset}
              refreshing={state.query.loading || Boolean(state.query.error)}
              canManage={editable}
              href={href(asset)}
              actions={
                <RowActions>
                  {toggle(asset)}
                  {operations(asset)}
                </RowActions>
              }
            />
          ))}
        {kind !== "mcp-connections" &&
          Boolean(state.query.data?.items.length) && (
            <DataTable
              label="资源目录"
              fixedColumns="both"
              className={
                catalog
                  ? "resource-directory-table model-connections-table"
                  : "resource-directory-table"
              }
            >
              <thead>
                <tr>
                  <th>名称</th>
                  {catalog && (
                    <>
                      <th>厂商 / 协议</th>
                      <th>模型 ID</th>
                      <th>凭据</th>
                    </>
                  )}
                  <th>修订</th>
                  <th>启用状态</th>
                  <th className="resource-directory-actions">操作</th>
                </tr>
              </thead>
              <tbody>
                {state.query.data?.items.map((asset) => (
                  <tr key={asset.id}>
                    <td>
                      <Link to={href(asset)}>
                        <strong>{asset.name}</strong>
                      </Link>
                    </td>
                    {catalog && (
                      <>
                        <td>
                          <strong>
                            {savedPreset(asset, catalog.data?.items ?? [])
                              ?.name ??
                              asset.preset_id ??
                              "自定义连接"}
                          </strong>
                          <small className="model-protocol">
                            {asset.provider
                              ? protocolLabels[asset.provider]
                              : "—"}
                          </small>
                        </td>
                        <td>
                          <EllipsisText
                            text={asset.model_ids?.join("、") || "—"}
                          />
                        </td>
                        <td>
                          {asset.has_credential === undefined
                            ? "—"
                            : asset.has_credential
                              ? "已配置"
                              : "未配置"}
                        </td>
                      </>
                    )}
                    <td>
                      <span className="directory-revision">
                        r{asset.revision}
                      </span>
                    </td>
                    <td>
                      <Status
                        value={asset.enabled ? "ENABLED" : "DISABLED"}
                        label={asset.enabled ? "已启用" : "已停止"}
                        tone={asset.enabled ? "success" : "warning"}
                      />
                    </td>
                    <td className="resource-directory-actions">
                      <RowActions>
                        {toggle(asset, true)}
                        {operations(asset)}
                      </RowActions>
                    </td>
                  </tr>
                ))}
              </tbody>
            </DataTable>
          )}
      </Panel>
    </WorkspaceFrame>
  );
}
