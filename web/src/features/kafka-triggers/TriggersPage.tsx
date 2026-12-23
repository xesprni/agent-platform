/** 触发器目录以服务端分页和 URL 筛选为准，不读取消息原文。 */
import { useCallback, useState } from "react";
import { Link, useLocation, useSearchParams } from "react-router-dom";
import { RefreshCw } from "lucide-react";
import {
  Button,
  Field,
  IconButton,
  Input,
  Loading,
  PageHeader,
  Pagination,
  Panel,
  WorkspaceFrame,
} from "../../components/ui";
import { useListPagination } from "../../hooks/usePagination";
import { withReturnTo } from "../../hooks/useListLocation";
import { useRequest } from "../../hooks/useRequest";
import { useDirectoryPageBounds } from "../resource-management/useDirectoryPageBounds";
import { useActionQueryFeedback } from "../resource-management/useActionQueryFeedback";
import { useAuth } from "../auth/AuthProvider";
import { triggerApi } from "./api";
import { TriggerTable } from "./TriggerTable";
import "./triggers.css";
import { kafkaTriggerConstraints } from "../../api/generated/kafkaTriggerConstraints";

export function TriggersPage() {
  const auth = useAuth();
  if (!auth.can("read")) return <p role="status">当前身份无触发器读取权限。</p>;
  return (
    <TriggerDirectory
      key={`${auth.user?.tenant_id}:${auth.user?.id}:${auth.can("edit")}:${auth.can("execute")}`}
    />
  );
}
function TriggerDirectory() {
  const { can } = useAuth();
  const location = useLocation();
  const source = `${location.pathname}${location.search}`;
  const [search, setSearch] = useSearchParams();
  const { page, setPage, pageSize, setPageSize, pageSizeOptions } =
    useListPagination();
  const params = new URLSearchParams({
    limit: String(pageSize),
    offset: String(page * pageSize),
  });
  for (const key of ["topic"]) {
    const value = search.get(key);
    if (value) params.set(key, value);
  }
  const queryKey = params.toString();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        triggerApi.list(new URLSearchParams(queryKey), signal),
      [queryKey],
    ),
    { keepPreviousData: true, previousDataKey: search.get("topic") ?? "" },
  );
  const { readError, reloadForAction, refresh } = useActionQueryFeedback(query);
  useDirectoryPageBounds({
    page,
    pageSize,
    total: query.data?.total,
    loading: query.loading,
    error: query.error,
    setPage,
  });
  const setFilter = (key: string, value: string) => {
    const next = new URLSearchParams(search);
    next.delete("page");
    if (value) next.set(key, value);
    else next.delete(key);
    setSearch(next);
  };
  return (
    <WorkspaceFrame
      label="Kafka 消费触发器工作区"
      header={
        <PageHeader
          title="Kafka 消费触发器"
          description="只接入明确绑定的数据源与 Topic，每个触发器实例绑定一个 Workflow，同一消息可命中多个实例。"
          actions={
            can("edit") &&
            can("execute") && (
              <Link
                className="ui-button ui-button--primary"
                to={withReturnTo("/kafka-triggers/new", source)}
              >
                创建触发器
              </Link>
            )
          }
        />
      }
      toolbar={
        <div className="toolbar kafka-trigger-filters">
          <div className="kafka-trigger-filter-actions">
            <TriggerTopicFilter
              key={search.get("topic") ?? ""}
              value={search.get("topic") ?? ""}
              onApply={(value) => setFilter("topic", value)}
            />
            <IconButton
              label="刷新触发器列表"
              disabled={query.loading}
              onClick={refresh}
            >
              <RefreshCw size={16} />
            </IconButton>
          </div>
        </div>
      }
      footer={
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
      <Panel className="directory-panel">
        <TriggerTable
          items={query.data?.items ?? []}
          source={source}
          canEdit={can("edit")}
          canExecute={can("execute")}
          reload={reloadForAction}
        />
        <Loading
          {...query}
          error={readError}
          empty={!query.data?.items.length}
          retry={refresh}
        />
      </Panel>
    </WorkspaceFrame>
  );
}
function TriggerTopicFilter({
  value,
  onApply,
}: {
  value: string;
  onApply: (value: string) => void;
}) {
  const [topic, setTopic] = useState(value);
  return (
    <form
      className="kafka-trigger-topic-filter list-filters list-filters__inline"
      onSubmit={(event) => {
        event.preventDefault();
        onApply(topic.trim());
      }}
    >
      <Field label="Kafka Topic">
        <Input
          placeholder="输入 Kafka Topic"
          value={topic}
          maxLength={kafkaTriggerConstraints.topicMaxLength}
          onChange={(event) => setTopic(event.target.value)}
        />
      </Field>
      <Button type="submit" variant="primary">
        搜索
      </Button>
      {Boolean(value || topic) && (
        <Button
          variant="quiet"
          onClick={() => {
            setTopic("");
            onApply("");
          }}
        >
          重置
        </Button>
      )}
    </form>
  );
}
