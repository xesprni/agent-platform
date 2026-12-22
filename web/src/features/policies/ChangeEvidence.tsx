/** 草稿证据投影：模拟与文本差异使用独立状态，保留完整原始结果以便核查。 */
import { Link } from "react-router-dom";
import { z } from "zod";
import {
  EmptyState,
  JsonDetails,
  MetadataList,
  Status,
} from "../../components/ui";
import { jsonObject } from "../../api/contracts";
import { resultSourceSchema } from "../../api/policyFallbackContracts";
import { NodeTrace } from "../runs/NodeTrace";
import { RunResult } from "../runs/RunResult";
import type { policyApi } from "./api";
import "./change-evidence.css";

export type ChangeDiff = Awaited<ReturnType<typeof policyApi.diff>>;
const simulationSchema = z.object({
  business_id: z.string().nullable().optional(),
  run_id: z.string().min(1),
  bundle_digest: z.string().optional(),
  result: z.unknown().optional(),
  status: z.string().optional(),
  fallback_result: jsonObject.nullable().optional(),
  effective_result: jsonObject.nullable().optional(),
  result_source: resultSourceSchema.optional(),
  trace: z.array(z.unknown()).optional(),
  error: z.unknown().optional(),
});

/** 固定模拟记录的链接进入运行页，回放沿用运行页已有的权限与固定版本流程。 */
export function SimulationEvidence({ value }: { value: unknown }) {
  if (value === undefined)
    return (
      <EmptyState
        title="尚未运行模拟"
        description="保存草稿后运行模拟，可查看输出和逐节点证据。"
      />
    );
  const parsed = simulationSchema.safeParse(value);
  if (!parsed.success)
    return <JsonDetails title="模拟响应（结构未识别）" value={value} />;
  const evidence = parsed.data;
  return (
    <section aria-label="模拟运行证据" className="change-evidence">
      <div className="toolbar">
        <h3>模拟结果</h3>
        <Link to={`/runs/${encodeURIComponent(evidence.run_id)}`}>
          查看运行与回放
        </Link>
      </div>
      <MetadataList
        items={[
          { label: "运行编号", value: evidence.run_id },
          { label: "内容摘要", value: evidence.bundle_digest ?? "未提供" },
          {
            label: "执行状态",
            value: evidence.status ? (
              <Status value={evidence.status} />
            ) : (
              "未提供"
            ),
          },
        ]}
      />
      <RunResult evidence={evidence} />
      {evidence.trace && <NodeTrace value={{ trace: evidence.trace }} />}
      <JsonDetails title="完整模拟响应" value={value} />
    </section>
  );
}

/** 以统一 diff 的原文作为事实；行首符号与颜色共同区分增加、删除和上下文。 */
export function ChangeDiffEvidence({
  value,
  dirty,
}: {
  value?: ChangeDiff;
  dirty: boolean;
}) {
  if (!value)
    return (
      <EmptyState
        title="尚未加载差异"
        description="获取已保存修订与基线版本之间的服务端差异。"
      />
    );
  return (
    <section aria-label="已保存修订差异" className="change-evidence">
      <MetadataList
        items={[
          { label: "候选修订", value: value.revision },
          { label: "基线版本", value: value.base_version ?? "无（新策略）" },
        ]}
      />
      {dirty && (
        <p className="muted">
          以下仅包含已保存修订，未保存的本地修改尚未纳入差异。
        </p>
      )}
      {value.diff ? (
        <pre
          className="change-diff"
          tabIndex={0}
          aria-label="文本差异：加号为新增，减号为删除"
        >
          {value.diff.split("\n").map((line, index) => (
            <span key={index} className={diffLineClass(line)}>
              {line}
              {"\n"}
            </span>
          ))}
        </pre>
      ) : (
        <p className="empty">已保存修订与基线内容一致。</p>
      )}
    </section>
  );
}

function diffLineClass(line: string): string {
  if (line.startsWith("+++") || line.startsWith("---") || line.startsWith("@@"))
    return "diff-context";
  if (line.startsWith("+")) return "diff-addition";
  if (line.startsWith("-")) return "diff-deletion";
  return "";
}
