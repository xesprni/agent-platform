/** 默认连接与自定义连接共用一个展示和测试入口，单条连接自己持有探测结果。 */
import { Cable, PlugZap } from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import {
  Button,
  Feedback,
  Loading,
  MetadataList,
  Status,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { mcpApi, transportName, type McpDiscovery } from "./mcpConnections";
import { useConnectionTest } from "./useConnectionTest";
import { McpToolCatalog } from "./McpToolCatalog";
import type { Asset } from "./types";
import "./mcp-connections.css";

export function DefaultMcpConnection({ name }: { name?: string }) {
  const query = useRequest(mcpApi.detail);
  const auth = useAuth();
  const detail = query.data;
  if (query.loading) return <Loading {...query} retry={query.reload} />;
  if (query.error || !detail) {
    // 列表接口已经确认默认连接存在。详情请求短暂失败时仍保留入口，
    // 避免一个公开元数据请求的错误把已配置的内置 MCP 从管理台移除。
    return (
      <section className="mcp-connection" aria-label={name ?? "默认 MCP"}>
        <div className="mcp-heading">
          <div className="mcp-identity">
            <Cable size={19} aria-hidden="true" />
            <h2>{name ?? "默认 MCP"}</h2>
            <span className="mcp-origin">默认连接</span>
          </div>
        </div>
        <Loading {...query} retry={query.reload} />
        {!query.loading && (
          <p className="muted">
            默认 MCP 公开详情暂时不可用，凭据不会在浏览器中展示。
          </p>
        )}
      </section>
    );
  }
  return (
    <McpConnection
      name={detail.name}
      heading={detail.name}
      origin="默认连接"
      canTest={auth.can("connections.manage") && auth.can("data.read")}
      request={(signal) => mcpApi.testDefault(detail, signal)}
      permissionHint="测试连接需要连接管理和数据读取权限"
    >
      <p className="muted mcp-scope">
        所有策略的 LLM
        节点和智能体均可使用此连接进行只读查询，无需单独绑定。智能体调用前需人工确认。
      </p>
      <MetadataList
        items={[
          { label: "服务地址", value: <code>{detail.url}</code> },
          { label: "传输协议", value: transportName(detail.transport) },
          { label: "认证方式", value: `${detail.authentication} · 令牌已配置` },
          { label: "超时时间", value: `${detail.timeout_seconds} 秒` },
        ]}
      />
    </McpConnection>
  );
}

interface CustomMcpConnectionProps {
  asset: Asset;
  canManage: boolean;
  href?: string;
  refreshing?: boolean;
  actions?: ReactNode;
}

function availability(asset: Asset) {
  if (asset.deleted_at) return "已删除";
  return asset.enabled ? "启用" : "停用";
}

/** 只用列表已返回的公开配置，不为每个自定义连接追加一次读取或猜测远端工具。 */
export function CustomMcpConnection({
  asset,
  canManage,
  href,
  refreshing,
  actions,
}: CustomMcpConnectionProps) {
  return (
    <McpConnection
      key={`${asset.id}:${asset.revision}:${asset.enabled}:${asset.deleted_at ?? ""}`}
      name={asset.name}
      origin={`自定义连接 · r${asset.revision}`}
      heading={href && <Link to={href}>{asset.name}</Link>}
      actions={actions}
      refreshing={refreshing}
      canTest={canManage && !asset.deleted_at}
      permissionHint={
        asset.deleted_at ? "已删除的连接无法测试" : "测试连接需要连接管理权限"
      }
      request={(signal) => mcpApi.testCustom(asset.id, signal)}
    >
      <MetadataList
        items={[
          { label: "服务地址", value: <code>{asset.url}</code> },
          { label: "传输协议", value: transportName(asset.transport) },
          {
            label: "访问凭据",
            value: asset.has_credential ? "已配置" : "未配置",
          },
          {
            label: "启用状态",
            value: availability(asset),
          },
        ]}
      />
    </McpConnection>
  );
}

interface McpTestProps {
  name: string;
  canTest: boolean;
  permissionHint: string;
  request: (signal: AbortSignal) => Promise<McpDiscovery>;
}

interface McpConnectionProps extends McpTestProps {
  origin: string;
  heading?: ReactNode;
  actions?: ReactNode;
  refreshing?: boolean;
  children: ReactNode;
}

function McpConnection({
  origin,
  heading,
  actions,
  refreshing,
  children,
  ...test
}: McpConnectionProps) {
  return (
    <section className="mcp-connection" aria-label={test.name}>
      <div className="mcp-heading">
        <div className="mcp-identity">
          <Cable size={19} aria-hidden="true" />
          {heading && <h2>{heading}</h2>}
          <span className="mcp-origin">{origin}</span>
        </div>
        {/* 重读时只撤销探测结果，保留启停、删除操作的待核验状态。 */}
        {!refreshing && <McpTest {...test} primary={!actions} />}
        {actions}
      </div>
      {children}
    </section>
  );
}

function McpTest({
  name,
  canTest,
  permissionHint,
  request,
  primary,
}: McpTestProps & { primary: boolean }) {
  const { pending, result, error, start } = useConnectionTest(request);
  return (
    <>
      <span role="status">
        {pending && <Status value="RUNNING" label="测试中" />}
        {error && <Status value="FAILED" label="连接失败" />}
        {result && <Status value="SUCCEEDED" label="已连通" />}
        {!pending && !result && !error && (
          <Status value={null} label="未测试" />
        )}
      </span>
      <div className="mcp-test">
        {result?.checked_at && (
          <span className="muted">
            {new Date(result.checked_at).toLocaleString("zh-CN", {
              hour12: false,
            })}{" "}
            · {result.duration_ms} ms
          </span>
        )}
        {result && <McpToolCatalog name={name} tools={result.tools} />}
        {canTest ? (
          <Button
            variant={primary ? "primary" : "secondary"}
            icon={<PlugZap size={16} aria-hidden="true" />}
            loading={pending}
            onClick={start}
          >
            {pending ? "正在测试…" : "测试连接"}
          </Button>
        ) : (
          <span className="muted">{permissionHint}</span>
        )}
      </div>
      <Feedback error={error} placement="inline" />
    </>
  );
}
