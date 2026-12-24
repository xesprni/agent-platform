import { DiagnosticText } from "../../components/DebugMode";
/** 固定目标、结果与尝试证据独立展示，不把未知外部状态显示为已回滚。 */
import { useCallback } from "react";
import {
  Link,
  useLocation,
  useParams,
  useSearchParams,
} from "react-router-dom";
import { RefreshCw } from "lucide-react";
import { api } from "../../api/client";
import {
  IconButton,
  JsonDetails,
  Loading,
  MetadataList,
  Tabs,
  Panel,
  TaskPage,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { useReturnTo, withReturnTo } from "../../hooks/useListLocation";
import { useAuth } from "../auth/AuthProvider";
import { deliveryDetailSchema, DeliveryPresentation } from "./contracts";
import { formatUtcDateTime } from "../../components/date-time/localDateTime";
import { DeliveryStatus } from "./DeliveryStatus";
import { DeliveryAttempts } from "./DeliveryAttempts";
import { DeliveryRetry } from "./DeliveryRetry";
import "./deliveries.css";

export function DeliveryDetail() {
  const { id = "" } = useParams();
  const auth = useAuth();
  const backTo = useReturnTo("/deliveries");
  if (!auth.can("read") || !auth.can("data.read"))
    return (
      <TaskPage title="投递详情" backTo={backTo}>
        <p role="status">读取固定结果与目标需要读取和数据读取权限。</p>
      </TaskPage>
    );
  return (
    <DeliveryDetailSession
      key={`${id}:${auth.user?.tenant_id}:${auth.user?.id}:${auth.can("execute")}`}
      id={id}
    />
  );
}
function DeliveryDetailSession({ id }: { id: string }) {
  const auth = useAuth();
  const backTo = useReturnTo("/deliveries");
  const location = useLocation();
  const [search, setSearch] = useSearchParams();
  const views = [
    { value: "summary", label: "投递概览" },
    { value: "output", label: "固定输出" },
    { value: "attempts", label: "尝试记录" },
  ];
  const view =
    views.find((item) => item.value === search.get("view"))?.value ?? "summary";
  const query = useRequest(
    useCallback(
      async (signal: AbortSignal) => {
        const result = await api.request(
          `/deliveries/${encodeURIComponent(id)}`,
          deliveryDetailSchema,
          { signal },
        );
        if (result.id !== id) throw new Error("投递详情身份不匹配。");
        return result;
      },
      [id],
    ),
  );
  const item = query.data;
  return (
    <TaskPage
      title="结果投递详情"
      backTo={backTo}
      layout="workspace"
      navigation={
        <Tabs
          label="投递详情视图"
          value={view}
          items={views}
          onChange={(value) => {
            const next = new URLSearchParams(search);
            next.set("view", value);
            setSearch(next);
          }}
        />
      }
      description={
        item
          ? `${item.output_id} · ${DeliveryPresentation.kinds[item.kind] ?? item.kind}`
          : id
      }
      actions={
        <>
          <IconButton label="刷新投递状态" onClick={query.reload}>
            <RefreshCw size={16} />
          </IconButton>
          {item && (
            <DeliveryRetry
              delivery={item}
              reload={query.reloadAsync}
              canExecute={auth.can("execute")}
              menu
            />
          )}
        </>
      }
    >
      <Loading {...query} retry={query.reload} />
      {item && (
        <>
          {view === "summary" && (
            <Panel title="投递事实">
              <MetadataList
                items={[
                  {
                    label: "状态",
                    value: <DeliveryStatus value={item.status} />,
                  },
                  {
                    label: "关联运行",
                    value: (
                      <Link
                        to={withReturnTo(
                          `/runs/${encodeURIComponent(item.run_id)}`,
                          `${location.pathname}${location.search}`,
                        )}
                      >
                        查看运行证据
                      </Link>
                    ),
                  },
                  { label: "稳定事件 ID", value: item.event_id },
                  { label: "策略版本", value: item.policy_version },
                  {
                    label: "投递尝试",
                    value: `${item.attempt} / ${item.max_attempts}`,
                  },
                  {
                    label: "最近错误",
                    value: item.error_code ? (
                      <DiagnosticText value={item.error_code} />
                    ) : (
                      "无"
                    ),
                  },
                  {
                    label: "下一次尝试",
                    value: DeliveryPresentation.nextAttempt(item),
                  },
                  {
                    label: "固定到期时间",
                    value: item.expires_at
                      ? formatUtcDateTime(item.expires_at)
                      : "未设置",
                  },
                  {
                    label: "确认送达时间",
                    value: item.sent_at
                      ? formatUtcDateTime(item.sent_at)
                      : "尚未确认",
                  },
                ]}
              />
              {item.status === "UNKNOWN" && (
                <p role="status">
                  上次投递可能已产生外部写入，不能视为已失败回滚。补投使用相同事件的幂等协议。
                </p>
              )}
            </Panel>
          )}
          {view === "output" && (
            <Panel title="固定输出证据">
              <JsonDetails title="统一结果载荷" value={item.payload} />
              <JsonDetails title="目标与连接修订" value={item.target} />
              {item.redis_command && (
                <JsonDetails
                  title="Redis 已解析写入内容"
                  value={item.redis_command}
                />
              )}
            </Panel>
          )}
          {view === "attempts" && (
            <Panel title="投递尝试记录">
              <DeliveryAttempts
                key={`${id}:${item.attempt}:${item.status}`}
                id={id}
              />
            </Panel>
          )}
        </>
      )}
    </TaskPage>
  );
}
