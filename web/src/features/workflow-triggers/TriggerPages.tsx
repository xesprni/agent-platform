/** 独立实例目录、配置与触发历史；HTTP和WS共享资源契约和运行追踪。 */
import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";
import {
  Button,
  DataTable,
  EllipsisText,
  Feedback,
  Loading,
  MetadataList,
  PageHeader,
  Pagination,
  Panel,
  TaskPage,
  WorkspaceFrame,
  CodeBlock,
} from "../../components/ui";
import { useListPagination } from "../../hooks/usePagination";
import { useMutation, useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { UnsavedChangesGuard } from "../../components/overlay/UnsavedChangesGuard";
import { TriggerEditor } from "./TriggerEditor";
import {
  workflowTriggerSchema,
  triggerRunSchema,
  TriggerDirectory,
  type WorkflowTrigger,
  type TriggerKind,
} from "./contracts";
import "./triggers.css";

export function WorkflowTriggersPage({ kind }: { kind: TriggerKind }) {
  const { can } = useAuth();
  return can("read") ? (
    <TriggerList key={kind} kind={kind} />
  ) : (
    <p role="status">当前身份无读取权限。</p>
  );
}
function TriggerList({ kind }: { kind: TriggerKind }) {
  const { can } = useAuth();
  const paging = useListPagination();
  const { page, pageSize } = paging;
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/workflow-triggers?kind=${kind}&limit=${pageSize}&offset=${page * pageSize}`,
          listSchema(workflowTriggerSchema),
          { signal },
        ),
      [kind, page, pageSize],
    ),
    { keepPreviousData: true, previousDataKey: kind },
  );
  return (
    <WorkspaceFrame
      header={
        <PageHeader
          title={TriggerDirectory.names[kind]}
          description="每个触发器实例调用一个 Workflow，统一编排工具并保留执行记录。"
          actions={
            can("applications.manage") && (
              <Link
                className="ui-button ui-button--primary"
                to={`${TriggerDirectory.path(kind)}/new`}
              >
                新建触发器
              </Link>
            )
          }
        />
      }
      toolbar={
        <Button onClick={query.reload} disabled={query.loading}>
          刷新列表
        </Button>
      }
      footer={
        query.data && (
          <Pagination
            page={page}
            pageSize={pageSize}
            total={query.data.total}
            onChange={paging.setPage}
            onPageSizeChange={paging.setPageSize}
          />
        )
      }
    >
      <Loading
        {...query}
        empty={!query.data?.items.length}
        retry={query.reload}
      />
      {Boolean(query.data?.items.length) && (
        <DataTable
          label={`${TriggerDirectory.names[kind]}实例`}
          className="workflow-trigger-table"
        >
          <thead>
            <tr>
              <th>实例名称</th>
              <th>关联 Workflow</th>
              <th>接入应用</th>
              <th>状态</th>
              <th>创建时间</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            {query.data?.items.map((row) => (
              <tr key={row.id}>
                <td>
                  <Link to={`${TriggerDirectory.path(kind)}/${row.id}`}>
                    <EllipsisText text={row.name} />
                  </Link>
                </td>
                <td>
                  <Link to={`/policies/${row.policy_id}`}>
                    <EllipsisText text={row.policy_name} />
                  </Link>
                </td>
                <td>
                  <EllipsisText text={row.application_name} />
                </td>
                <td>{row.enabled ? "已启用" : "已暂停"}</td>
                <td>{new Date(row.created_at).toLocaleString("zh-CN")}</td>
                <td>
                  <Link
                    className="ui-button"
                    to={`${TriggerDirectory.path(kind)}/${row.id}`}
                  >
                    配置 / 记录
                  </Link>
                </td>
              </tr>
            ))}
          </tbody>
        </DataTable>
      )}
    </WorkspaceFrame>
  );
}
export function WorkflowTriggerCreatePage({ kind }: { kind: TriggerKind }) {
  const { can, user } = useAuth();
  const navigate = useNavigate();
  const [dirty, setDirty] = useState(false);
  const [saved, setSaved] = useState<WorkflowTrigger>();
  useEffect(() => {
    if (saved && !dirty)
      navigate(`${TriggerDirectory.path(kind)}/${saved.id}`, { replace: true });
  }, [saved, dirty, navigate, kind]);
  return (
    <TaskPage
      title={`新建${TriggerDirectory.names[kind]}`}
      backTo={TriggerDirectory.path(kind)}
    >
      <UnsavedChangesGuard
        dirty={dirty}
        resourceKey={`trigger-new:${kind}:${user?.id}`}
        resourceName="触发器配置"
      />
      {can("applications.manage") ? (
        <TriggerEditor
          key={kind}
          kind={kind}
          onSaved={setSaved}
          onDirtyChange={setDirty}
        />
      ) : (
        <p role="status">当前身份无触发器管理权限。</p>
      )}
    </TaskPage>
  );
}
export function WorkflowTriggerDetailPage({ kind }: { kind: TriggerKind }) {
  const { id } = useParams();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/workflow-triggers/${encodeURIComponent(id ?? "")}`,
          workflowTriggerSchema,
          {
            signal,
          },
        ),
      [id],
    ),
  );
  if (query.data && query.data.kind !== kind)
    return <p role="status">触发器类别不匹配，请从对应目录进入。</p>;
  return (
    <TaskPage
      title={query.data?.name ?? "触发器详情"}
      backTo={TriggerDirectory.path(kind)}
    >
      <Loading {...query} retry={query.reload} />
      {query.data && (
        <TriggerDetail
          key={`${query.data.id}:${query.data.revision}`}
          trigger={query.data}
          reload={query.reloadAsync}
        />
      )}
    </TaskPage>
  );
}
function TriggerDetail({
  trigger,
  reload,
}: {
  trigger: WorkflowTrigger;
  reload: () => Promise<void>;
}) {
  const { can } = useAuth();
  const [dirty, setDirty] = useState(false);
  const mutation = useMutation();
  const paging = useListPagination();
  const { page, pageSize } = paging;
  const runs = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/workflow-triggers/${trigger.id}/runs?limit=${pageSize}&offset=${page * pageSize}`,
          listSchema(triggerRunSchema),
          { signal },
        ),
      [trigger.id, page, pageSize],
    ),
  );
  const address = `${trigger.kind === "WEBSOCKET" ? window.location.origin.replace(/^http/, "ws") : window.location.origin}${trigger.endpoint}`;
  const event = {
    request_id: "unique-request-id",
    business_id: "ORDER-001",
    subject_id: "USER-001",
    event_time: "2026-12-04T00:00:00Z",
    data: {},
  };
  return (
    <div className="form-stack">
      <UnsavedChangesGuard
        dirty={dirty}
        resourceKey={`trigger:${trigger.id}`}
        resourceName={trigger.name}
      />
      <Panel title="调用配置">
        <MetadataList
          items={[
            { label: "调用地址", value: address },
            { label: "状态", value: trigger.enabled ? "已启用" : "已暂停" },
            {
              label: "Workflow",
              value: (
                <Link to={`/policies/${trigger.policy_id}`}>
                  {trigger.policy_name}
                </Link>
              ),
            },
            {
              label: "接入应用",
              value: (
                <Link to={`/system/applications/${trigger.application_id}`}>
                  {trigger.application_name}
                </Link>
              ),
            },
          ]}
        />
        <p>
          每次接受时固定当前发布的 Workflow 版本；相同应用内 request_id
          须唯一，重试使用原值。接受后返回运行编号，执行脚本、Skill、策略、MCP
          等工具的过程在运行记录查看。
        </p>
        {trigger.kind === "HTTP" ? (
          <p>
            使用 POST 和 Authorization: Bearer
            &lt;应用凭据&gt;，正文为下列事件。
          </p>
        ) : (
          <p>
            连接后先发送认证帧{" "}
            {JSON.stringify({
              type: "authenticate",
              access_token: "<应用凭据>",
            })}
            ，收到 ready 后发送事件。服务端返回 accepted 和运行编号；不在 URL
            中传递凭据。
          </p>
        )}
        <CodeBlock text={JSON.stringify(event, null, 2)} />
      </Panel>
      {can("applications.manage") && (
        <Panel title="实例管理">
          <TriggerEditor
            kind={trigger.kind}
            editing={trigger}
            onDirtyChange={setDirty}
            onSaved={() => {
              void mutation.run(reload, "配置已更新");
            }}
          />
          <Feedback error={mutation.error} />
        </Panel>
      )}
      <Panel title="触发记录">
        <Button onClick={runs.reload} disabled={runs.loading}>
          刷新记录
        </Button>
        <Loading
          {...runs}
          empty={!runs.data?.items.length}
          retry={runs.reload}
        />
        {Boolean(runs.data?.items.length) && (
          <DataTable label="触发执行记录">
            <thead>
              <tr>
                <th>运行编号</th>
                <th>Workflow 版本</th>
                <th>执行状态</th>
                <th>触发时间</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {runs.data?.items.map((run) => (
                <tr key={run.id}>
                  <td>
                    <Link to={`/runs/${run.id}`}>{run.id}</Link>
                  </td>
                  <td>v{run.policy_version}</td>
                  <td>{run.status}</td>
                  <td>{new Date(run.created_at).toLocaleString("zh-CN")}</td>
                  <td>
                    <Link to={`/runs/${run.id}`}>逐节点追踪</Link>
                  </td>
                </tr>
              ))}
            </tbody>
          </DataTable>
        )}
        {runs.data && (
          <Pagination
            page={page}
            pageSize={pageSize}
            total={runs.data.total}
            onChange={paging.setPage}
            onPageSizeChange={paging.setPageSize}
          />
        )}
      </Panel>
    </div>
  );
}
