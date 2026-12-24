import { useActionQueryFeedback } from "../resource-management/useActionQueryFeedback";
import "../resource-management/directory-tables.css";
import { useListPagination } from "../../hooks/usePagination";
import { useDirectoryPageBounds } from "../resource-management/useDirectoryPageBounds";
import { RefreshCw, Pencil, History, FileClock } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";
import {
  Pagination,
  PageHeader,
  Field,
  Loading,
  Feedback,
  DataTable,
  Disclosure,
  RowActions,
  WorkspaceFrame,
  Button,
  IconButton,
  Input,
  EllipsisText,
  Select,
  useToast,
} from "../../components/ui";
import { FormDialog } from "../../components/overlay/FormDialog";
import { UnsavedChangesGuard } from "../../components/overlay/UnsavedChangesGuard";
import { withReturnTo } from "../../hooks/useListLocation";
import { useMutation, useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import type { components } from "../../api/generated/openapi";
import { agentSchema, agentSummarySchema, defaultConfig } from "./types";
import { AgentManagementActions } from "./AgentManagementActions";
import { AgentNavigation } from "./agentNavigation";
import "./agent-config.css";
export function AgentsPage() {
  const { user } = useAuth();
  return <AgentsPageSession key={`${user?.tenant_id}:${user?.id}`} />;
}
function AgentsPageSession() {
  const { page, setPage, pageSize, setPageSize, pageSizeOptions } =
    useListPagination();
  const { can, user } = useAuth();
  const allowed = can("read");
  const identity = user ? `${user.tenant_id}:${user.id}` : null;
  const [visibility, setVisibility] = useState<"private" | "tenant">("tenant");
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        allowed && identity
          ? api.request(
              `/agents?offset=${page * pageSize}&limit=${pageSize}`,
              listSchema(agentSummarySchema),
              { signal },
            )
          : Promise.resolve(null),
      [page, pageSize, allowed, identity],
    ),
    {
      keepPreviousData: true,
      previousDataKey: JSON.stringify([identity, allowed]),
    },
  );

  useDirectoryPageBounds({
    page,
    pageSize,
    total: query.data?.total,
    loading: query.loading,
    error: query.error,
    setPage,
  });
  const { readError, reloadForAction, refresh } = useActionQueryFeedback(query);
  const mutation = useMutation();
  const toast = useToast();
  const [name, setName] = useState("");
  const navigate = useNavigate();
  const location = useLocation();
  const source = `${location.pathname}${location.search}`;
  const [actionDirty, setActionDirty] = useState<Record<string, boolean>>({});
  const [creating, setCreating] = useState(false);
  const [createdId, setCreatedId] = useState("");
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  useEffect(() => {
    if (createdId)
      navigate(
        withReturnTo(`/agents/${encodeURIComponent(createdId)}/edit`, source),
      );
  }, [createdId, navigate, source]);
  const dirty =
    creating && !createdId && (name !== "" || visibility !== "tenant");
  return (
    <>
      <UnsavedChangesGuard
        dirty={dirty || Object.values(actionDirty).some(Boolean)}
        resourceKey={`${identity}:new-agent`}
        resourceName="新 Agent"
      />
      <WorkspaceFrame
        header={
          <PageHeader
            actions={
              can("edit") && (
                <Button
                  variant="primary"
                  onClick={() => {
                    setName("");
                    setVisibility("tenant");
                    setCreating(true);
                  }}
                >
                  新建 Agent
                </Button>
              )
            }
            title="Agent 管理"
            description="管理用于 Agent 对话与 Workflow 节点的 Agent 配置、版本和权限。"
          />
        }
        toolbar={
          allowed && (
            <div className="toolbar agents-directory-toolbar">
              <IconButton
                label="刷新列表"
                disabled={query.loading}
                onClick={refresh}
              >
                <RefreshCw size={16} aria-hidden="true" />
              </IconButton>
              <span className="spacer" />
              <span className="muted">
                {query.data ? `${query.data.total} 个 Agent` : "读取目录"}
              </span>
            </div>
          )
        }
        footer={
          allowed &&
          query.data && (
            <Pagination
              page={page}
              pageSize={pageSize}
              pageSizeOptions={pageSizeOptions}
              onPageSizeChange={setPageSize}
              total={query.data.total}
              onChange={setPage}
            />
          )
        }
      >
        <Loading
          {...query}
          error={readError}
          empty={!query.data?.items.length}
          retry={refresh}
        />
        {!allowed && <p>当前身份无读取 Agent 列表的权限。</p>}
        {allowed && query.data && (
          <DataTable
            fixedColumns="both"
            label="Agent 目录"
            className="agents-directory"
          >
            <thead>
              <tr>
                <th>名称与说明</th>
                <th>发布与草稿</th>
                <th>可见范围</th>
                <th>启用状态</th>
                <th className="agent-directory-actions">操作</th>
              </tr>
            </thead>
            <tbody>
              {query.data.items.map((agent) => {
                const path = (
                  view: "overview" | "conversation" | "runs" | "versions",
                ) =>
                  withReturnTo(
                    AgentNavigation.detailPath(agent.id, view),
                    source,
                  );
                const canConverse = AgentNavigation.canConverse(
                  agent,
                  can("execute"),
                );
                return (
                  <tr key={agent.id}>
                    <td>
                      <Link to={path("overview")}>
                        <strong>{agent.name}</strong>
                      </Link>
                      <small className="agent-directory-description">
                        <EllipsisText
                          text={agent.description || "尚未填写说明"}
                        />
                      </small>
                      <div className="agent-directory-mobile-facts">
                        <Disclosure title="版本与范围">
                          <p>
                            {agent.active_revision
                              ? `已发布 r${agent.active_revision}`
                              : "未发布"}{" "}
                            · 草稿 r{agent.revision} ·{" "}
                            {agent.visibility === "private"
                              ? "仅拥有者"
                              : "租户内可见"}
                          </p>
                          <p>{agent.description || "尚未填写说明"}</p>
                          {!canConverse && (
                            <p>
                              对话条件：
                              {!can("execute")
                                ? "当前身份无执行权限"
                                : !agent.enabled
                                  ? "停用期间不可进入对话"
                                  : "发布配置后可进入对话"}
                            </p>
                          )}
                        </Disclosure>
                      </div>
                    </td>
                    <td>
                      <span className="directory-revision">
                        {agent.active_revision
                          ? `已发布 r${agent.active_revision}`
                          : "未发布"}
                      </span>
                      <small>草稿 r{agent.revision}</small>
                    </td>
                    <td>
                      {agent.visibility === "private"
                        ? "仅拥有者"
                        : "租户内可见"}
                    </td>
                    <AgentManagementActions
                      presentation="inline"
                      agent={agent}
                      onReload={reloadForAction}
                      onDirtyChange={(value) =>
                        setActionDirty((current) =>
                          current[agent.id] === value
                            ? current
                            : { ...current, [agent.id]: value },
                        )
                      }
                      menuItems={[
                        ...(can("edit") && AgentNavigation.isExecutable(agent)
                          ? [
                              {
                                id: "edit",
                                label: "编辑配置",
                                icon: <Pencil size={16} />,
                                group: "navigate",
                                onSelect: () =>
                                  navigate(
                                    withReturnTo(
                                      `/agents/${encodeURIComponent(agent.id)}/edit`,
                                      source,
                                    ),
                                  ),
                              },
                            ]
                          : []),
                        {
                          id: "runs",
                          label: "查看运行历史",
                          icon: <History size={16} />,
                          group: "navigate",
                          onSelect: () => navigate(path("runs")),
                        },
                        {
                          id: "versions",
                          label: "版本记录",
                          icon: <FileClock size={16} />,
                          group: "navigate",
                          onSelect: () => navigate(path("versions")),
                        },
                      ]}
                      renderControls={({ toggle, menu }) => (
                        <>
                          <td>{toggle}</td>
                          <td className="agent-directory-actions">
                            <RowActions>
                              {canConverse && (
                                <Link to={path("conversation")}>进入对话</Link>
                              )}
                              {menu}
                            </RowActions>
                            {!canConverse && (
                              <small className="agent-directory-unavailable">
                                {!can("execute")
                                  ? "当前身份无执行权限"
                                  : !agent.enabled
                                    ? "停用期间不可进入对话"
                                    : "发布配置后可进入对话"}
                              </small>
                            )}
                          </td>
                        </>
                      )}
                    />
                  </tr>
                );
              })}
            </tbody>
          </DataTable>
        )}
      </WorkspaceFrame>
      <FormDialog
        open={creating && can("edit")}
        title="新建 Agent"
        description="创建配置草稿后继续完整配置；不会自动发布。"
        contextKey={`${identity}:new-agent:${can("edit")}`}
        onClose={() => setCreating(false)}
        dirty={dirty}
        pending={mutation.pending}
        footer={
          <Button
            type="submit"
            form="create-agent"
            variant="primary"
            disabled={mutation.pending || !can("edit")}
          >
            创建配置草稿
          </Button>
        }
      >
        <form
          id="create-agent"
          className="form-stack"
          onSubmit={(event) => {
            event.preventDefault();
            if (!can("edit") || mutation.pending || createdId) return;
            void mutation.run(async () => {
              const agent = await api.request("/agents", agentSchema, {
                method: "POST",
                body: {
                  name,
                  visibility,
                  config: defaultConfig(),
                } satisfies components["schemas"]["CreateAgentCommand"],
              });
              if (!alive.current) return;
              toast.notify("Agent已创建");
              setCreatedId(agent.id);
            });
          }}
        >
          <Field label="名称">
            <Input
              data-dialog-initial
              required
              disabled={mutation.pending}
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </Field>
          <Field label="新 Agent 可见范围">
            <Select
              value={visibility}
              disabled={mutation.pending}
              onChange={(event) =>
                setVisibility(
                  event.target.value === "private" ? "private" : "tenant",
                )
              }
            >
              <option value="tenant">租户内可见</option>
              <option value="private">仅拥有者</option>
            </Select>
          </Field>
        </form>
        <Feedback error={mutation.error} />
      </FormDialog>
    </>
  );
}
