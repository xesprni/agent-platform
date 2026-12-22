/** 从当前策略投递目标读取兜底消息契约与业务编号路径，预览不修改草稿。 */
import { Fragment, useId, useState } from "react";
import type { PolicyBundle } from "../../../api/contracts";
import type { ResultOutput } from "../../../api/resultOutputContracts";
import { CodeBlock, Disclosure, Field, Select } from "../../../components/ui";
import { OutputEditorDefaults } from "../outputs/constants";
import {
  kafkaMessageMapping,
  platformSchema,
} from "../outputs/messageContract";
import { businessIdPaths } from "./businessIdPaths";

function isFallbackStatus(status: ResultOutput["statuses"][number]) {
  return status === "FAILED" || status === "TIMED_OUT";
}

export function FallbackResultPreview({
  bundle,
  pending,
}: {
  bundle: PolicyBundle;
  pending: boolean;
}) {
  const headingId = useId();
  const [selected, setSelected] = useState("");
  const fallback = bundle.fallback;
  if (!fallback) return null;

  const targets = (bundle.outputs ?? []).filter(
    (output) =>
      output.kind === "kafka" && output.statuses.some(isFallbackStatus),
  );
  const target = targets.find((output) => output.id === selected) ?? targets[0];
  const mapping = target && kafkaMessageMapping(target);
  const field = fallback.business_id_field;
  const result = field
    ? { ...fallback.result, [field]: "<本次运行的业务 ID>" }
    : fallback.result;
  const resultBlock = (
    <CodeBlock language="json" text={JSON.stringify(result, null, 2)} />
  );
  const sourcePaths =
    !target?.sources.length || target.sources.includes("KAFKA")
      ? [
          ...new Set(
            bundle.kafka_inputs?.entries.map(
              (entry) => entry.request.business_id,
            ),
          ),
        ].filter(Boolean)
      : [];
  const idPaths = target
    ? businessIdPaths(
        mapping?.body ?? {
          business_id: { $path: "event.business_id" },
          result: { $path: "result" },
        },
        field,
      )
    : [];

  return (
    <section className="form-stack" aria-labelledby={headingId}>
      <h4 id={headingId}>{target ? "Kafka 兜底消息" : "策略内部兜底结果"}</h4>
      {pending && (
        <p role="status">预览显示已应用的配置。应用下方修改后更新。</p>
      )}
      {targets.length > 1 && (
        <Field label="兜底消息投递目标">
          <Select
            value={target.id}
            onChange={(event) => setSelected(event.target.value)}
          >
            {targets.map((output) => (
              <option key={output.id} value={output.id}>
                {output.id} · {output.topic}
              </option>
            ))}
          </Select>
        </Field>
      )}
      {target && (
        <p>
          Topic <code>{target.topic || "尚未填写"}</code>
          {" · "}
          {target.statuses
            .filter(isFallbackStatus)
            .map((status) => OutputEditorDefaults.statuses[status])
            .join("、")}
        </p>
      )}
      {sourcePaths.length > 0 && (
        <p className="muted">
          Kafka 触发器从 <code>{sourcePaths.join("、")}</code> 读取业务编号。
        </p>
      )}
      {idPaths.length > 0 && (
        <p>
          消息正文中直接引用业务编号的字段为{" "}
          {idPaths.map((path, index) => (
            <Fragment key={path}>
              {index > 0 && "、"}
              <code>{path}</code>
            </Fragment>
          ))}
          。
        </p>
      )}
      {target ? (
        <>
          <h5>兜底消息正文 JSON Schema</h5>
          <CodeBlock
            language="json"
            text={JSON.stringify(
              mapping?.body_schema ?? platformSchema(bundle, false),
              null,
              2,
            )}
          />
          {mapping && (
            <Disclosure title="查看 Kafka 正文映射模板" keepMounted={false}>
              <CodeBlock
                language="json"
                text={JSON.stringify(mapping.body, null, 2)}
              />
            </Disclosure>
          )}
          <Disclosure title="查看策略内部兜底结果" keepMounted={false}>
            {resultBlock}
          </Disclosure>
          <p className="muted">单笔消息正文见「结果投递 → 固定输出」。</p>
        </>
      ) : (
        resultBlock
      )}
    </section>
  );
}
