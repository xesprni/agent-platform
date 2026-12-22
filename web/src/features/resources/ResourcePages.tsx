import { useActionQueryFeedback } from "../resource-management/useActionQueryFeedback";
/** 资源创建、只读详情与完整编辑路由；身份或对象变化立即销毁旧草稿和请求。 */
import {
  Button,
  ConfirmationDialog,
  Feedback,
  JsonDetails,
  JsonView,
  Loading,
  MetadataList,
  Panel,
  Tabs,
  RowActions,
} from "../../components/ui";
import { useCallback, useEffect, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { TaskPage } from "../../components/TaskPage";
import { UnsavedChangesGuard } from "../../components/overlay/UnsavedChangesGuard";

import { useReturnTo, withReturnTo } from "../../hooks/useListLocation";
import { useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { resourceApi } from "./api";
import { ResourceHistory } from "./ResourceHistory";
import { ResourceStateToggle } from "./ResourceStateToggle";
import { type ResourceFormSection, ResourceForm } from "./ResourceForm";
import { useModelProviderCatalog } from "./ModelProviderDirectory";
import { protocolLabels, type ModelPreset } from "./modelProviders";
import { ResourceFormLabels } from "./constants";
import { SkillContentView } from "./SkillContent";
import { ResourceOperations } from "./ResourceOperations";
import { CustomMcpConnection } from "./McpConnection";
import { useResourceSave } from "./useResourceSave";
import {
  resourceDraft,
  resourceLabels,
  type Asset,
  type ResourceKind,
  type ResourceDraft,
} from "./types";
import "./resources.css";
type Mode = "create" | "detail" | "edit";
export function ResourceCreatePage({ kind }: { kind: ResourceKind }) {
  return <ResourceRoute kind={kind} mode="create" />;
}
export function ResourceDetailPage({ kind }: { kind: ResourceKind }) {
  return <ResourceRoute kind={kind} mode="detail" />;
}
export function ResourceEditPage({ kind }: { kind: ResourceKind }) {
  return <ResourceRoute kind={kind} mode="edit" />;
}
function ResourceRoute({ kind, mode }: { kind: ResourceKind; mode: Mode }) {
  const auth = useAuth();
  const { id = "" } = useParams();
  const location = useLocation();
  const backTo = useReturnTo(
    mode === "edit" ? `/${kind}/${encodeURIComponent(id)}` : `/${kind}`,
  );
  const editable = auth.can(kind === "skills" ? "edit" : "connections.manage");
  if (!auth.can("read") || (mode !== "detail" && !editable))
    return (
      <TaskPage backLabel="返回" title={resourceLabels[kind]} backTo={backTo}>
        <p role="status">
          当前账号无{mode === "detail" ? "读取" : "编辑"}此类资源的权限。
        </p>
      </TaskPage>
    );
  const context = `${auth.user?.tenant_id}:${auth.user?.id}:${auth.user?.permissions.join(",")}:${kind}:${id}:${mode}:${location.search}`;
  return mode === "create" ? (
    <ResourceTask key={context} kind={kind} backTo={backTo} />
  ) : (
    <LoadedResource
      key={context}
      kind={kind}
      id={id}
      mode={mode}
      backTo={backTo}
      editable={editable}
    />
  );
}
function LoadedResource({
  kind,
  id,
  mode,
  backTo,
  editable,
}: {
  kind: ResourceKind;
  id: string;
  mode: "detail" | "edit";
  backTo: string;
  editable: boolean;
}) {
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
      (signal: AbortSignal) => resourceApi.detail(kind, id, signal),
      [kind, id],
    ),
  );
  const { readError, reloadForAction, refresh } = useActionQueryFeedback(query);

  if (mode === "edit" && query.data && !query.error && !query.data.deleted_at)
    return (
      <ResourceTask
        key={`${id}:${query.data.revision}`}
        kind={kind}
        asset={query.data}
        backTo={backTo}
      />
    );
  const asset = query.data;
  return (
    <TaskPage
      layout="workspace"
      navigation={
        <Tabs
          label="资源详情视图"
          value={view}
          onChange={changeView}
          items={[
            { value: "overview", label: "概览" },
            {
              value: "config",
              label: kind === "skills" ? "技能内容" : "公开配置",
            },
            { value: "history", label: "版本历史" },
          ]}
        />
      }
      backLabel="返回"
      title={asset?.name ?? resourceLabels[kind]}
      backTo={backTo}
      actions={
        asset && (
          <RowActions>
            {editable && !asset.deleted_at && (
              <Link
                className="ui-button ui-button--primary ui-header-action"
                to={withReturnTo(
                  `/${kind}/${encodeURIComponent(id)}/edit`,
                  withReturnTo(`/${kind}/${encodeURIComponent(id)}`, backTo),
                )}
              >
                编辑配置
              </Link>
            )}
            <ResourceStateToggle
              key={`state:${asset.id}:${asset.revision}:${asset.enabled}`}
              kind={kind}
              asset={asset}
              editable={editable && !asset.deleted_at}
              reload={reloadForAction}
            />
            <ResourceOperations
              onHistory={() => changeView("history")}
              key={`${asset.id}:${asset.revision}:${asset.enabled}`}
              kind={kind}
              asset={asset}
              editable={editable && !asset.deleted_at}
              reload={reloadForAction}
            />
          </RowActions>
        )
      }
    >
      <Loading {...query} error={readError} retry={refresh} />
      {!query.loading && !query.error && asset && (
        <div>
          <section
            className="resource-read-section"
            hidden={view !== "overview"}
          >
            <Panel title="已保存配置">
              {kind === "mcp-connections" ? (
                <CustomMcpConnection asset={asset} canManage={editable} />
              ) : (
                <MetadataList
                  items={[
                    { label: "类型", value: resourceLabels[kind] },
                    ...(kind === "model-connections"
                      ? [
                          {
                            label: "厂商标识",
                            value: asset.preset_id ?? "自定义连接",
                          },
                          {
                            label: "API 协议",
                            value: asset.provider
                              ? protocolLabels[asset.provider]
                              : "—",
                          },
                          { label: "服务地址", value: asset.base_url ?? "—" },
                          {
                            label: "模型 ID",
                            value: asset.model_ids?.join("、") || "—",
                          },
                          {
                            label: "凭据",
                            value:
                              asset.has_credential === undefined
                                ? "—"
                                : asset.has_credential
                                  ? "已配置"
                                  : "未配置",
                          },
                        ]
                      : []),
                    { label: "修订", value: `r${asset.revision}` },
                    {
                      label: "状态",
                      value: asset.deleted_at
                        ? "已删除"
                        : asset.enabled
                          ? "启用"
                          : "停用",
                    },
                  ]}
                />
              )}
              {kind === "skills" && <p>{asset.description}</p>}
              <JsonDetails title="技术信息" value={{ id: asset.id }} />
            </Panel>
          </section>
          <section className="resource-read-section" hidden={view !== "config"}>
            {kind === "skills" ? (
              <SkillContentView
                text={asset.content ?? ""}
                files={asset.files}
                documentKey={`skill:${asset.id}:${asset.revision}`}
              />
            ) : (
              <JsonView value={asset} />
            )}
          </section>
          {historyVisited && (
            <section
              className="resource-read-section"
              hidden={view !== "history"}
            >
              <ResourceHistory
                kind={kind}
                assetId={asset.id}
                name={asset.name}
              />
            </section>
          )}
        </div>
      )}
    </TaskPage>
  );
}
interface ResourceTaskProps {
  kind: ResourceKind;
  asset?: Asset;
  backTo: string;
}
function ResourceTask(props: ResourceTaskProps) {
  return props.kind === "model-connections" ? (
    <ModelTask {...props} />
  ) : (
    <ResourceTaskBody {...props} />
  );
}
function ModelTask(props: ResourceTaskProps) {
  const catalog = useModelProviderCatalog();
  const location = useLocation();
  const selected = props.asset
    ? null
    : new URLSearchParams(location.search).get("preset_id");
  const initialPreset = catalog.data?.items.find((p) => p.id === selected);
  if (selected && !initialPreset)
    return (
      <TaskPage
        layout="workspace"
        title="创建模型连接"
        backLabel="返回"
        backTo={props.backTo}
      >
        <Loading {...catalog} retry={catalog.reload} />
        {!catalog.loading && !catalog.error && (
          <p role="alert">未找到所选厂商，请返回大模型管理重新选择。</p>
        )}
      </TaskPage>
    );
  return (
    <ResourceTaskBody
      {...props}
      presets={catalog.data?.items}
      initialPreset={initialPreset}
      catalogError={catalog.error}
      retryCatalog={catalog.reload}
    />
  );
}
function ResourceTaskBody({
  kind,
  asset,
  backTo,
  presets,
  initialPreset,
  catalogError,
  retryCatalog,
}: ResourceTaskProps & {
  presets?: ModelPreset[];
  initialPreset?: ModelPreset;
  catalogError?: string;
  retryCatalog?: () => void;
}) {
  const navigate = useNavigate();
  const [dirty, setDirty] = useState(false);
  const [section, setSection] = useState<ResourceFormSection>("basic");
  const [stateDraft, setStateDraft] = useState<ResourceDraft>();
  const state = useResourceSave({ kind, asset });
  useEffect(() => {
    if (state.submitted)
      setStateDraft((current) =>
        current ? { ...current, secret: "" } : current,
      );
  }, [state.submitted]);
  useEffect(() => {
    if (!state.completed) return;
    const detailPath = `/${kind}/${encodeURIComponent(state.completed)}`;
    const sourcePath = backTo.split(/[?#]/)[0];
    navigate(
      sourcePath === detailPath ? backTo : withReturnTo(detailPath, backTo),
      { replace: true },
    );
  }, [state.completed, navigate, kind, backTo]);
  return (
    <TaskPage
      layout="workspace"
      navigation={
        <Tabs
          label="资源配置章节"
          value={section}
          onChange={setSection}
          items={[
            { value: "basic", label: "基础信息" },
            ...(kind === "skills"
              ? [{ value: "content" as const, label: "正文与预览" }]
              : [
                  ...(kind === "model-connections"
                    ? [{ value: "capabilities" as const, label: "模型能力" }]
                    : []),
                ]),
          ]}
        />
      }
      footer={
        <RowActions label="资源保存操作">
          <Button onClick={() => navigate(backTo)} disabled={state.pending}>
            取消
          </Button>
          <Button
            type="submit"
            form="resource-edit-form"
            variant="primary"
            disabled={state.pending || state.submitted}
          >
            {asset ? "保存新修订" : ResourceFormLabels.createActions[kind]}
          </Button>
        </RowActions>
      }
      backLabel="返回"
      title={
        asset ? `编辑 ${asset.name}` : ResourceFormLabels.createActions[kind]
      }
      backTo={backTo}
      description={
        asset
          ? `${asset.name} · r${asset.revision}，保存产生新修订。`
          : kind === "skills"
            ? "编写技能正文与说明，保存后可查看版本记录。"
            : kind === "model-connections"
              ? "配置模型服务地址、访问密钥与模型能力。"
              : "配置 MCP 服务地址、访问凭据与允许使用的工具。"
      }
    >
      <UnsavedChangesGuard
        dirty={dirty && !state.submitted}
        resourceKey={`${kind}:${asset?.id ?? "new"}:${asset?.revision ?? 0}`}
        resourceName={asset?.name ?? resourceLabels[kind]}
      />
      <Panel>
        <Feedback
          error={state.error}
          notice={
            state.submitted
              ? "操作已提交；当前仅重新读取对象，不能再次创建或轮换密钥。"
              : undefined
          }
        />
        {state.submitted && (
          <Button
            disabled={state.pending}
            onClick={() =>
              void state.save(resourceDraft(asset)).catch(() => undefined)
            }
          >
            重新读取已保存对象
          </Button>
        )}
        {catalogError && (
          <Feedback
            placement="inline"
            error={catalogError}
            retry={retryCatalog}
          />
        )}
        <ResourceForm
          presets={presets}
          initialPreset={initialPreset}
          kind={kind}
          section={section}
          onSectionChange={setSection}
          formId="resource-edit-form"
          hideActions
          asset={asset}
          editable
          pending={state.pending}
          submitted={state.submitted}
          onDirtyChange={setDirty}
          onSave={async (draft) => {
            if (asset && draft.enabled !== asset.enabled) setStateDraft(draft);
            else await state.save(draft);
          }}
          onCancel={() => navigate(backTo)}
        />
      </Panel>
      <ConfirmationDialog
        open={stateDraft !== undefined}
        contextKey={`${kind}:${asset?.id}:${asset?.revision}:${stateDraft?.enabled}`}
        title={
          stateDraft?.enabled ? "启用资源并保存配置" : "停用资源并保存配置"
        }
        confirmLabel="确认并保存新修订"
        description="本次保存同时改变当前启停许可。已有运行继续引用固定修订。"
        onClose={() => setStateDraft(undefined)}
        onConfirm={async () => {
          if (stateDraft) await state.save(stateDraft);
        }}
      />
    </TaskPage>
  );
}
