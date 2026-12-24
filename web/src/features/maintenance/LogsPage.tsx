/** 脱敏日志按页查看。关闭调试、撤权或换文件时立即卸载旧读取会话。 */
import { useCallback, useState, useEffect, useRef } from "react";
import { Link } from "react-router-dom";
import { useRequest, useMutation } from "../../hooks/useRequest";
import { useDebugMode } from "../../components/DebugMode";
import { useAuth } from "../auth/AuthProvider";
import {
  Button,
  Field,
  Select,
  Input,
  PageHeader,
  Panel,
  Loading,
  WorkspaceFrame,
  CodeBlock,
  EmptyState,
  Feedback,
} from "../../components/ui";
import { maintenance } from "./api";
import "./maintenance.css";

export default function LogsPage() {
  const { can } = useAuth();
  const { enabled } = useDebugMode();
  if (!can("security.audit.read") || !enabled)
    return (
      <WorkspaceFrame header={<PageHeader title="系统日志排查" />}>
        <p role="status">
          {!can("security.audit.read") ? (
            "仅安全管理员可以访问日志。"
          ) : (
            <>
              请先在<Link to="/settings">系统设置</Link>开启调试模式。
            </>
          )}
        </p>
      </WorkspaceFrame>
    );
  return <LogDirectory />;
}
function LogDirectory() {
  const query = useRequest(maintenance.files);
  const [selected, choose] = useState("");
  const file = query.data?.includes(selected) ? selected : query.data?.[0];
  return (
    <WorkspaceFrame
      header={
        <PageHeader
          title="系统日志排查"
          description="从最新记录开始查找。每次访问和下载都会记录在安全审计中。"
          actions={
            <Button onClick={query.reload} disabled={query.loading}>
              刷新文件
            </Button>
          }
        />
      }
    >
      <Loading {...query} retry={query.reload} />
      {query.data?.length === 0 && (
        <EmptyState
          title="还没有日志文件"
          description="请确认服务已经启动，并检查日志目录的读写权限。"
        />
      )}
      {file && !query.error && (
        <Panel>
          <Field label="服务日志">
            <Select value={file} onChange={(e) => choose(e.target.value)}>
              {query.data?.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </Select>
          </Field>
          <LogSearch key={file} file={file} />
        </Panel>
      )}
    </WorkspaceFrame>
  );
}
const defaultLimit = "100";
function LogSearch({ file }: { file: string }) {
  const [level, setLevel] = useState("");
  const [keyword, setKeyword] = useState("");
  const [trace, setTrace] = useState("");
  const [limit, setLimit] = useState(defaultLimit);
  const [params, search] = useState(() => new URLSearchParams({ file, limit }));
  const results = useRequest(
    useCallback(
      (signal: AbortSignal) => maintenance.lines(params, signal),
      [params],
    ),
  );
  const mutation = useMutation();
  const download = useRef<AbortController>();
  useEffect(() => () => download.current?.abort(), []);
  const before = results.data?.before;
  return (
    <>
      <form
        className="list-filters"
        onSubmit={(event) => {
          event.preventDefault();
          const next = new URLSearchParams({ file, limit });
          if (level) next.set("level", level);
          if (keyword) next.set("keyword", keyword);
          if (trace) next.set("trace_id", trace.trim());
          search(next);
        }}
      >
        <Field label="级别">
          <Select value={level} onChange={(e) => setLevel(e.target.value)}>
            <option value="">全部级别</option>
            {["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"].map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="追踪号 trace_id">
          <Input
            value={trace}
            onChange={(e) => setTrace(e.target.value)}
            maxLength={64}
          />
        </Field>
        <Field label="关键词">
          <Input
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            maxLength={128}
          />
        </Field>
        <Field label="最多显示">
          <Select value={limit} onChange={(e) => setLimit(e.target.value)}>
            {[50, 100, 200, 500].map((n) => (
              <option key={n} value={n}>
                {n} 行
              </option>
            ))}
          </Select>
        </Field>
        <div className="list-filters__actions">
          <Button type="submit" variant="primary" loading={results.loading}>
            查询最新
          </Button>
          <Button
            onClick={() => {
              setLevel("");
              setKeyword("");
              setTrace("");
              setLimit(defaultLimit);
              search(new URLSearchParams({ file, limit: defaultLimit }));
            }}
          >
            重置筛选
          </Button>
          <Button
            loading={mutation.pending}
            onClick={() =>
              void mutation.run(async () => {
                const abort = new AbortController();
                download.current = abort;
                await maintenance.download(file, abort.signal);
              }, "已请求保存日志文件")
            }
          >
            下载整份日志
          </Button>
        </div>
      </form>
      <Feedback error={mutation.error} notice={mutation.notice} />
      <Loading {...results} retry={results.reload} />
      {results.data &&
        !results.error &&
        (results.data.lines.length ? (
          <div className="log-results">
            <CodeBlock text={results.data.lines.join("\n")} language="日志" />
          </div>
        ) : (
          <EmptyState
            title="本页没有匹配记录"
            description="可以调整筛选条件或查看更早的记录。"
          />
        ))}
      {before != null && (
        <Button
          disabled={results.loading}
          onClick={() => {
            const next = new URLSearchParams(params);
            next.set("before", String(before));
            search(next);
          }}
        >
          查看更早记录
        </Button>
      )}
    </>
  );
}
