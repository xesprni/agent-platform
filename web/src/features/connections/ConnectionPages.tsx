import { useActionQueryFeedback } from "../resource-management/useActionQueryFeedback";
/** 可深链的连接任务：详情默认只读，配置和 Doris 授权分别进入独立页面。 */
import { useCallback, useEffect, useState } from "react";
import {
  Link,
  Navigate,
  useLocation,
  useNavigate,
  useParams,
} from "react-router-dom";
import { api } from "../../api/client";
import { TaskPage } from "../../components/TaskPage";
import { UnsavedChangesGuard } from "../../components/overlay/UnsavedChangesGuard";
import {
  JsonDetails,
  Loading,
  MetadataList,
  Panel,
  RowActions,
  Tabs,
} from "../../components/ui";
import { useReturnTo, withReturnTo } from "../../hooks/useListLocation";
import { useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { ConnectionCreateForm } from "./ConnectionCreateForm";
import { ConnectionEditor } from "./ConnectionEditor";
import { ConnectionOperations } from "./ConnectionOperations";
import { DorisGrants } from "./DorisGrants";
import { ConnectionHistory } from "./ConnectionHistory";
import { ConnectionStateToggle } from "./ConnectionStateToggle";
import type { ConnectionFormSection } from "./ConnectionConfigForm";
import { connectionDetailSchema, type ConnectionDetail } from "./types";
import "./connections.css";
import {
  ConnectionDirectoryCategory,
  type ConnectionCategory,
} from "./directoryCategory";
import { ConnectionPresentation } from "./presentation";
import {
  ConnectionConfigurationSummary,
  connectionEndpoint,
} from "./ConnectionConfigurationSummary";
type Mode = "create" | "detail" | "edit" | "grants";
export function ConnectionCreatePage() {
  return <ConnectionRoute mode="create" />;
}
export function ConnectionDetailPage() {
  return <ConnectionRoute mode="detail" />;
}
export function ConnectionEditPage() {
  return <ConnectionRoute mode="edit" />;
}
export function DorisGrantsPage() {
  return <ConnectionRoute mode="grants" />;
}
function ConnectionRoute({ mode }: { mode: Mode }) {
  const auth = useAuth();
  const { id = "" } = useParams();
  const location = useLocation();
  const category = ConnectionDirectoryCategory.fromPath(location.pathname);
  const base = ConnectionDirectoryCategory.base(category);
  const backTo = useReturnTo(
    mode === "edit" || mode === "grants"
      ? `${base}/${encodeURIComponent(id)}`
      : base,
  );
  if (
    !auth.can("read") ||
    (mode !== "detail" && !auth.can("connections.manage"))
  )
    return (
      <TaskPage
        backLabel="返回"
        title={ConnectionDirectoryCategory.labels[category]}
        backTo={backTo}
      >
        <p role="status">
          当前账号无{mode === "detail" ? "读取" : "管理"}数据连接的权限。
        </p>
      </TaskPage>
    );
  const context = `${auth.user?.tenant_id}:${auth.user?.id}:${auth.user?.permissions.join(",")}:${id}:${mode}:${category}:${location.search}`;
  return mode === "create" ? (
    <ConnectionTask key={context} category={category} backTo={backTo} />
  ) : (
    <LoadedConnection
      key={context}
      category={category}
      id={id}
      mode={mode}
      backTo={backTo}
    />
  );
}
function LoadedConnection({
  category,
  id,
  mode,
  backTo,
}: {
  id: string;
  category: ConnectionCategory;
  mode: Exclude<Mode, "create">;
  backTo: string;
}) {
  const auth = useAuth();
  const [dirty, setDirty] = useState(false);
  const location = useLocation();
  const [view, setView] = useState<"overview" | "config" | "history">(
    new URLSearchParams(location.search).get("view") === "history"
      ? "history"
      : "overview",
  );
  const [historyVisited, setHistoryVisited] = useState(view === "history");
  const changeView = (next: typeof view) => {
    if (next === "history") setHistoryVisited(true);
    setView(next);
  };
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/connections/${encodeURIComponent(id)}`,
          connectionDetailSchema.refine(
            (value) => value.id === id,
            "连接响应与当前对象不一致",
          ),
          { signal },
        ),
      [id],
    ),
  );
  const { readError, reloadForAction, refresh } = useActionQueryFeedback(query);

  const connection = query.data;
  if (
    connection &&
    connection.kind !== "http" &&
    !ConnectionDirectoryCategory.isDatabase(connection.kind)
  )
    return (
      <TaskPage title="不支持的数据库类型" backTo="/connections">
        <p role="status">Kafka属于消息中间件，不在数据库连接管理范围内。</p>
      </TaskPage>
    );

  if (
    connection &&
    !query.error &&
    ConnectionDirectoryCategory.fromKind(connection.kind) !== category
  ) {
    const path = ConnectionDirectoryCategory.detail(id, connection.kind);
    return (
      <Navigate
        replace
        to={`${path}${mode === "edit" ? "/edit" : ""}${location.search}`}
      />
    );
  }
  if (connection && !query.error && mode === "edit" && !connection.deleted_at)
    return (
      <ConnectionTask
        key={`${id}:${connection.revision}`}
        backTo={backTo}
        connection={connection}
        category={category}
      />
    );
  if (mode === "grants" && connection && !query.error)
    return (
      <TaskPage
        layout="workspace"
        backLabel="返回"
        title={`${connection.name} · 旧版 Doris 授权协议`}
        backTo={backTo}
      >
        <DorisGrants connectionId={id} backTo={backTo} />
      </TaskPage>
    );
  return (
    <TaskPage
      layout="workspace"
      navigation={
        <Tabs
          label="连接详情视图"
          value={view}
          onChange={changeView}
          items={[
            { value: "overview", label: "概览" },
            { value: "config", label: "公开配置" },
            { value: "history", label: "历史修订" },
          ]}
        />
      }
      backLabel="返回"
      title={
        connection?.name ??
        `${ConnectionDirectoryCategory.labels[category]}详情`
      }
      backTo={backTo}
      actions={
        connection &&
        mode === "detail" && (
          <RowActions>
            {auth.can("connections.manage") && !connection.deleted_at && (
              <>
                <Link
                  className="ui-button ui-button--primary ui-header-action"
                  to={withReturnTo(
                    `${ConnectionDirectoryCategory.detail(id, connection.kind)}/edit`,
                    withReturnTo(
                      ConnectionDirectoryCategory.detail(id, connection.kind),
                      backTo,
                    ),
                  )}
                >
                  编辑配置
                </Link>
              </>
            )}
            {!connection.deleted_at && (
              <ConnectionStateToggle
                key={`${connection.id}:${connection.enabled}`}
                connection={connection}
                canManage={auth.can("connections.manage")}
                reload={reloadForAction}
              />
            )}
            <ConnectionOperations
              onHistory={() => changeView("history")}
              key={`${connection.id}:${connection.revision}:${connection.credential_generation}:${connection.enabled}:${connection.deleted_at}`}
              connection={connection}
              canManage={auth.can("connections.manage")}
              reload={reloadForAction}
              onDirtyChange={setDirty}
            />
          </RowActions>
        )
      }
    >
      <UnsavedChangesGuard
        dirty={dirty}
        resourceKey={`connection:${id}`}
        resourceName="连接凭据轮换"
      />
      <Loading {...query} error={readError} retry={refresh} />
      {mode !== "detail" && connection && (
        <p role="status">
          {connection.deleted_at
            ? "此连接已软删除，历史信息可查看，不能修改。"
            : "此连接不支持 Doris 数据授权。"}
        </p>
      )}
      {!query.loading && !query.error && connection && (
        <div>
          <section
            className="connection-read-section"
            hidden={view !== "overview"}
          >
            <Panel title="连接概览">
              <MetadataList
                items={[
                  {
                    label: "类型",
                    value: ConnectionPresentation.kind(
                      connection.kind,
                      connection.config.doris_version,
                    ),
                  },
                  {
                    label: "连接地址",
                    value: connectionEndpoint(
                      connection.kind,
                      connection.config,
                    ),
                  },
                  { label: "配置修订", value: `r${connection.revision}` },
                  {
                    label: "凭据代次",
                    value: connection.credential_generation,
                  },
                  {
                    label: "兼容范围",
                    value: connection.credential_revisions
                      ? connection.credential_revisions
                          .map((value) => `r${value}`)
                          .join("、")
                      : "尚未逐修订验证",
                  },
                  {
                    label: "状态",
                    value: connection.deleted_at
                      ? "已删除（历史保留）"
                      : connection.enabled
                        ? "启用"
                        : "停用",
                  },
                ]}
              />
              {(connection.kind === "sql" || connection.kind === "doris") && (
                <p className="muted">
                  数据库账号决定 SQL
                  权限。默认数据库可空，仅用于解析未限定的库表名。
                </p>
              )}
              <JsonDetails title="连接技术信息" value={{ id: connection.id }} />
            </Panel>
          </section>
          <section
            className="connection-read-section"
            hidden={view !== "config"}
            aria-label="公开连接配置"
          >
            <ConnectionConfigurationSummary
              kind={connection.kind}
              config={connection.config}
            />
            <JsonDetails title="完整公开配置 JSON" value={connection.config} />
          </section>
          {historyVisited && (
            <section
              className="connection-read-section"
              hidden={view !== "history"}
            >
              <ConnectionHistory
                connectionId={id}
                current={connection.revision}
                selected={[]}
                onChange={() => undefined}
                disabled
                readOnly
              />
            </section>
          )}
        </div>
      )}
    </TaskPage>
  );
}
function ConnectionTask({
  category,
  connection,
  backTo,
}: {
  category: ConnectionCategory;
  connection?: ConnectionDetail;
  backTo: string;
}) {
  const [dirty, setDirty] = useState(false);
  const [section, setSection] = useState<ConnectionFormSection>("address");
  const navigate = useNavigate();
  const [savedId, setSavedId] = useState<string>();
  const completed = useCallback((id: string) => setSavedId(id), []);
  useEffect(() => {
    if (!savedId) return;
    const detailPath = `${ConnectionDirectoryCategory.base(category)}/${encodeURIComponent(savedId)}`;
    const sourcePath = backTo.split(/[?#]/)[0];
    navigate(
      sourcePath === detailPath ? backTo : withReturnTo(detailPath, backTo),
      { replace: true },
    );
  }, [savedId, navigate, backTo, category]);
  return (
    <TaskPage
      layout="workspace"
      scroll="delegated"
      navigation={
        <Tabs
          label="连接配置章节"
          value={section}
          onChange={setSection}
          items={[
            { value: "address", label: "基础信息" },
            { value: "limits", label: "高级参数" },
            { value: "json", label: "原始配置" },
          ]}
        />
      }
      backLabel="返回"
      title={
        connection
          ? `编辑 ${connection.name}`
          : category === "http"
            ? "新建 HTTP API"
            : "新建数据库连接"
      }
      backTo={backTo}
      description={
        connection
          ? `基于 r${connection.revision} 保存新的固定修订。`
          : "配置数据源地址与访问凭据，高级参数可按需调整。"
      }
    >
      <UnsavedChangesGuard
        dirty={dirty}
        resourceKey={`${connection?.id ?? "new"}:${connection?.revision ?? 0}`}
        resourceName={connection?.name ?? "新连接"}
      />
      <div className="connection-editor-panel">
        {connection ? (
          <ConnectionEditor
            cancelTo={backTo}
            section={section}
            onSectionChange={setSection}
            connection={connection}
            canManage
            onSaved={completed}
            onDirtyChange={setDirty}
          />
        ) : (
          <ConnectionCreateForm
            category={category}
            cancelTo={backTo}
            section={section}
            onSectionChange={setSection}
            canManage
            onCreated={completed}
            onDirtyChange={setDirty}
          />
        )}
      </div>
    </TaskPage>
  );
}
