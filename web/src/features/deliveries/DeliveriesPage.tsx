import { DiagnosticText } from "../../components/DebugMode";
import { useListPagination, usePagination } from "../../hooks/usePagination";
import { useDirectoryPageBounds } from "../resource-management/useDirectoryPageBounds";
/** 策略投递目录和运行内投递目录共用摘要查询及操作组件。 */
import { useCallback, useEffect, useRef, useState } from "react";
import { useLocation, useSearchParams } from "react-router-dom";
import { RefreshCw } from "lucide-react";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";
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
import {
  DateTimeRangePicker,
  type DateTimeRangeValue,
} from "../../components/date-time/DateTimeRangePicker";
import {
  isoToLocalDateTime,
  localDateTimeToUtc,
} from "../../components/date-time/localDateTime";
import { destinationSchema } from "./destinationContracts";
import { PolicyFilter } from "../../components/PolicyFilter";

import { scheduleVisibleTimeout } from "../../hooks/scheduleVisibleTimeout";
import { useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { deliverySchema, DeliveryPresentation } from "./contracts";
import { DeliveryTable } from "./DeliveryTable";
import "./deliveries.css";

export function DeliveriesPage() {
  const auth = useAuth();
  if (!auth.can("read")) return <p role="status">当前身份无投递读取权限。</p>;
  return (
    <DeliveryDirectory
      key={`${auth.user?.tenant_id}:${auth.user?.id}:${auth.can("execute")}:${auth.can("data.read")}`}
    />
  );
}
function DeliveryDirectory() {
  const [search, setSearch] = useSearchParams();
  const { page, setPage, pageSize, setPageSize, pageSizeOptions } =
    useListPagination();
  const location = useLocation();
  const auth = useAuth();
  const params = new URLSearchParams({
    limit: String(pageSize),
    offset: String(page * pageSize),
  });
  const startTime = readDeliveryTimeFilter(search.get("start_at"), "开始时间");
  const endTime = readDeliveryTimeFilter(search.get("end_at"), "结束时间");
  for (const key of [
    "destination_id",
    "policy_id",
    "run_id",
    "status",
    "kind",
    "message",
    "start_at",
    "end_at",
  ]) {
    const value = search.get(key);
    if (
      (key === "start_at" && startTime.error) ||
      (key === "end_at" && endTime.error)
    )
      continue;
    if (value) params.set(key, value);
  }
  const path = `/deliveries?${params}`;
  const filterScope = new URLSearchParams(params);
  filterScope.delete("offset");
  filterScope.delete("limit");
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(path, listSchema(deliverySchema), { signal }),
      [path],
    ),
    { keepPreviousData: true, previousDataKey: filterScope.toString() },
  );

  const { data: pollPage, error: pollError, reload: pollReload } = query;
  // 对等待/执行中的记录有限刷新，重试后可看到实际回执，不无限轮询待投递样例。
  const polling = useRef({ signature: "", remaining: 0 });
  useEffect(() => {
    if (query.loading) return;
    const signature =
      pollPage?.items
        .filter((item) =>
          ["PENDING", "SENDING", "RETRY_WAIT"].includes(item.status),
        )
        .map((item) => `${item.id}:${item.status}`)
        .join("|") ?? "";
    if (signature !== polling.current.signature)
      polling.current = {
        signature,
        remaining: DeliveryPresentation.refreshAttempts,
      };
    if (!signature || pollError || polling.current.remaining <= 0) return;
    return scheduleVisibleTimeout(() => {
      polling.current.remaining--;
      pollReload();
    }, DeliveryPresentation.refreshIntervalMs);
  }, [pollPage, pollError, pollReload, query.loading]);
  useDirectoryPageBounds({
    page,
    pageSize,
    total: query.data?.total,
    loading: query.loading,
    error: query.error,
    setPage,
  });
  const destinationId = search.get("destination_id") ?? "";
  const destination = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        destinationId
          ? api.request(
              `/delivery-destinations/${encodeURIComponent(destinationId)}`,
              destinationSchema,
              { signal },
            )
          : Promise.resolve(null),
      [destinationId],
    ),
  );
  const topic = destination.data?.configuration.topic;
  return (
    <WorkspaceFrame
      label="结果投递工作区"
      header={
        <PageHeader
          title={
            topic
              ? `Kafka Topic：${topic}`
              : destination.data
                ? `${destination.data.name} · 投递记录`
                : "结果投递"
          }
          description={
            destination.data
              ? `${destination.data.name} · 查看消息发送结果，重试使用原消息，不重新执行 Workflow。`
              : "查看消息发送结果，重试使用原消息，不重新执行 Workflow。"
          }
          actions={
            <IconButton label="刷新投递列表" onClick={query.reload}>
              <RefreshCw size={16} />
            </IconButton>
          }
        />
      }
      toolbar={
        <DeliveryRecordFilters
          search={search}
          canReadData={auth.can("data.read")}
          onApply={(values) => {
            const next = new URLSearchParams(search);
            next.delete("page");
            for (const [key, value] of Object.entries(values)) {
              if (value) next.set(key, value);
              else next.delete(key);
            }
            setSearch(next);
          }}
        />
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
        {destination.error && (
          <p role="alert">
            目标信息加载失败：
            <DiagnosticText value={destination.error} />
          </p>
        )}
        <Loading
          {...query}
          empty={!query.data?.items.length}
          retry={query.reload}
        />
        <DeliveryTable
          items={query.data?.items ?? []}
          source={`${location.pathname}${location.search}`}
          canReadData={auth.can("data.read")}
          canExecute={auth.can("execute")}
          reload={query.reloadAsync}
        />
      </Panel>
    </WorkspaceFrame>
  );
}
/** 筛选草稿统一确认后提交，分页链接保留目标上下文和原始UTC时间。 */
function DeliveryRecordFilters({
  search,
  canReadData,
  onApply,
}: {
  search: URLSearchParams;
  canReadData: boolean;
  onApply: (values: Record<string, string>) => void;
}) {
  const startTime = readDeliveryTimeFilter(search.get("start_at"), "开始时间");
  const endTime = readDeliveryTimeFilter(search.get("end_at"), "结束时间");
  const appliedMessage = search.get("message") ?? "";
  const appliedWorkflow = search.get("policy_id") ?? "";
  const [message, setMessage] = useState(appliedMessage),
    [workflow, setWorkflow] = useState(appliedWorkflow);
  const [range, setRange] = useState<DateTimeRangeValue>({
    start: startTime.local,
    end: endTime.local,
  });
  const [error, setError] = useState(
    [startTime.error, endTime.error].filter(Boolean).join(" "),
  );
  // 仅在已提交的筛选变化时同步草稿，分页与历史导航保留同一策略目录实例。
  useEffect(() => {
    setMessage(appliedMessage);
    setWorkflow(appliedWorkflow);
    setRange({ start: startTime.local, end: endTime.local });
    setError([startTime.error, endTime.error].filter(Boolean).join(" "));
  }, [
    appliedMessage,
    appliedWorkflow,
    startTime.local,
    endTime.local,
    startTime.error,
    endTime.error,
  ]);
  return (
    <form
      className="delivery-record-filters list-filters"
      onSubmit={(event) => {
        event.preventDefault();
        try {
          const start = localDateTimeToUtc(range.start, "开始时间") ?? "",
            end = localDateTimeToUtc(range.end, "结束时间") ?? "";
          if (start && end && new Date(start) > new Date(end))
            throw new Error("开始时间不能晚于结束时间。");
          setError("");
          onApply({
            message: canReadData ? message.trim() : "",
            policy_id: workflow,
            start_at: start,
            end_at: end,
          });
        } catch (cause) {
          setError(cause instanceof Error ? cause.message : "时间范围无效");
        }
      }}
    >
      <Field label="消息内容">
        <Input
          disabled={!canReadData}
          value={message}
          maxLength={DeliveryPresentation.maxMessageSearchChars}
          placeholder={canReadData ? "搜索消息内容" : "需要数据读取权限"}
          onChange={(e) => setMessage(e.target.value)}
        />
      </Field>
      <PolicyFilter
        label="Workflow"
        allLabel="全部 Workflow"
        value={workflow}
        onChange={setWorkflow}
      />
      <Field label="时间范围" hint="未发送记录按创建时间筛选。">
        <DateTimeRangePicker
          value={range}
          onChange={setRange}
          aria-describedby={error ? "delivery-time-range-error" : undefined}
          aria-invalid={Boolean(error)}
        />
      </Field>
      {error && (
        <p id="delivery-time-range-error" role="alert">
          {error}
        </p>
      )}
      <div className="delivery-record-filters__actions">
        <Button type="submit" variant="primary">
          搜索
        </Button>
        <Button
          onClick={() => {
            setError("");
            onApply({
              message: "",
              policy_id: "",
              start_at: "",
              end_at: "",
              status: "",
              run_id: "",
            });
          }}
        >
          重置
        </Button>
      </div>
    </form>
  );
}

interface DeliveryTimeFilter {
  local: string;
  error: string;
}

/** 读取旧链接的时间筛选；非法值清空草稿并由页面提示修正方式。 */
function readDeliveryTimeFilter(
  value: string | null,
  label: string,
): DeliveryTimeFilter {
  if (!value) return { local: "", error: "" };
  try {
    return { local: isoToLocalDateTime(value, label), error: "" };
  } catch (cause) {
    const reason = cause instanceof Error ? cause.message : `${label}无效。`;
    return {
      local: "",
      error: `URL 中的${label}无效，已忽略。${reason}`,
    };
  }
}

export function RunDeliveries({ runId }: { runId: string }) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const location = useLocation();
  const auth = useAuth();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/deliveries?run_id=${encodeURIComponent(runId)}&limit=${pageSize}&offset=${page * pageSize}`,
          listSchema(deliverySchema),
          { signal },
        ),
      [runId, page, pageSize],
    ),
  );
  return (
    <>
      <Loading
        {...query}
        empty={!query.data?.items.length}
        retry={query.reload}
      />
      {Boolean(query.data?.items.length) && (
        <DeliveryTable
          items={query.data?.items ?? []}
          source={`${location.pathname}${location.search}`}
          canReadData={auth.can("data.read")}
          canExecute={auth.can("execute")}
          reload={query.reloadAsync}
        />
      )}
      {query.data && (
        <Pagination
          pageSize={pageSize}
          onPageSizeChange={setPageSize}
          page={page}
          total={query.data.total}
          onChange={setPage}
        />
      )}
    </>
  );
}
