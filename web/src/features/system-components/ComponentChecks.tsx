/** 组件按运行进程、共享依赖展示；证据和维护动作始终对应同一条检查记录。 */
import {
  BotMessageSquare,
  Boxes,
  Clock3,
  Cpu,
  Database,
  Download,
  Inbox,
  ListTree,
  Send,
  Server,
  type LucideIcon,
} from "lucide-react";
import persistenceSqlUrl from "../../../../sql/initialize_agent_persistence.sql?url&no-inline";
import { DataTable, Status, type StatusTone } from "../../components/ui";
import type { ComponentMetrics, SystemComponent } from "./api";
import { ComponentDistribution } from "./ComponentDistribution";
import { ComponentReadings } from "./ComponentReadings";
import { InitializePersistence } from "./InitializePersistence";

const componentInfo: Record<
  SystemComponent["key"],
  { label: string; icon: LucideIcon }
> = {
  api: { label: "API 服务", icon: Server },
  database: { label: "MySQL 数据库", icon: Database },
  broker: { label: "任务队列", icon: ListTree },
  worker: { label: "Celery Worker", icon: Cpu },
  beat: { label: "Celery Beat", icon: Clock3 },
  kafka_ingress: { label: "Kafka 接入进程", icon: Inbox },
  result_delivery: { label: "结果投递进程", icon: Send },
  agent_persistence: { label: "Agent 对话存储", icon: BotMessageSquare },
};
const componentOrder: readonly SystemComponent["key"][] = [
  "api",
  "worker",
  "beat",
  "kafka_ingress",
  "result_delivery",
  "database",
  "broker",
  "agent_persistence",
];
const stateLabels: Record<
  SystemComponent["state"],
  { label: string; tone: StatusTone }
> = {
  ready: { label: "就绪", tone: "success" },
  standby: { label: "备用", tone: "neutral" },
  starting: { label: "启动中", tone: "info" },
  unavailable: { label: "不可用", tone: "danger" },
  unobserved: { label: "未观测", tone: "neutral" },
  needs_initialization: { label: "待初始化", tone: "warning" },
  inconsistent: { label: "结构不一致", tone: "danger" },
};

interface MaintenanceProps {
  canManage: boolean;
  disabled: boolean;
  reload: () => Promise<void>;
  onDialogChange: (open: boolean) => void;
}

function PersistenceActions({
  component,
  canManage,
  disabled,
  reload,
  onDialogChange,
}: MaintenanceProps & { component: SystemComponent }) {
  if (component.state !== "needs_initialization" && component.state !== "ready")
    return null;
  return (
    <div className="component-check__maintenance">
      {component.state === "needs_initialization" && (
        <p>
          应用账号没有建表权限时，请由 DBA
          确认目标库中六张对话存储表均未创建后执行。完成后点击「重新检查」。
        </p>
      )}
      <div>
        <a
          className="ui-button ui-button--secondary"
          href={persistenceSqlUrl}
          download="initialize_agent_persistence.sql"
        >
          <Download size={14} aria-hidden="true" />
          下载初始化 SQL
        </a>
        {component.state === "needs_initialization" &&
          (component.can_initialize && canManage ? (
            <InitializePersistence
              disabled={disabled}
              reload={reload}
              contextKey={JSON.stringify([
                component.state,
                component.missing_tables,
              ])}
              onDialogChange={onDialogChange}
            />
          ) : (
            <span>请联系部署所属租户的管理员初始化</span>
          ))}
      </div>
    </div>
  );
}

function ComponentCheck({
  component,
  metrics,
  ...maintenance
}: MaintenanceProps & {
  component: SystemComponent;
  metrics?: ComponentMetrics | null;
}) {
  const { icon: Icon, label } = componentInfo[component.key];
  return (
    <tr className="component-check">
      <th scope="row">
        <div className="component-check__name">
          <span className="component-check__icon">
            <Icon size={17} aria-hidden="true" />
          </span>
          <span>{label}</span>
        </div>
      </th>
      <td className="component-check__status">
        <Status value={component.state} {...stateLabels[component.state]} />
      </td>
      <td className="component-check__readings">
        <ComponentReadings component={component} metrics={metrics} />
        <ComponentDistribution componentKey={component.key} metrics={metrics} />
      </td>
      <td className="component-check__detail">
        <p>{component.detail}</p>
        {component.missing_tables.length > 0 && (
          <p className="component-check__missing">
            缺少表{" "}
            {component.missing_tables.map((name) => (
              <code key={name}>{name}</code>
            ))}
          </p>
        )}
        {component.key === "agent_persistence" && (
          <PersistenceActions component={component} {...maintenance} />
        )}
      </td>
    </tr>
  );
}

export function ComponentChecks({
  components,
  metrics,
  ...maintenance
}: MaintenanceProps & {
  components: readonly SystemComponent[];
  metrics?: ComponentMetrics | null;
}) {
  const byKey = new Map(
    components.map((component) => [component.key, component]),
  );
  return (
    <section
      className="component-checks"
      aria-labelledby="component-checks-heading"
    >
      <h2 id="component-checks-heading" className="component-monitor__title">
        <Boxes size={19} aria-hidden="true" />
        组件明细
      </h2>
      <p className="component-checks__scope">
        进程指标来自本次响应的副本，队列深度覆盖共享
        Broker。时间按本地时区显示。
      </p>
      <DataTable
        label="组件监控明细"
        className="component-checks__table"
        density="comfortable"
        stickyHeader={false}
      >
        <thead>
          <tr>
            <th scope="col">组件</th>
            <th scope="col">状态</th>
            <th scope="col">监控指标</th>
            <th scope="col">检查说明</th>
          </tr>
        </thead>
        <tbody>
          {componentOrder.map((key) => {
            const component = byKey.get(key);
            return component ? (
              <ComponentCheck
                key={key}
                component={component}
                metrics={metrics}
                {...maintenance}
              />
            ) : null;
          })}
        </tbody>
      </DataTable>
    </section>
  );
}
