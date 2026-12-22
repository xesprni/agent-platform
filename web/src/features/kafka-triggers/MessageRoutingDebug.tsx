/** 样例只发给无副作用预览接口；结果按当前配置指纹展示，避免旧结果误导。 */
import { useEffect, useRef, useState } from "react";
import { errorMessage } from "../../api/client";
import { Button, Feedback, Field, Status, Textarea } from "../../components/ui";
import type { JsonObject } from "../../api/contracts";
import { triggerApi } from "./api";
import type {
  PreviewRoutesCommand,
  RouteDraft,
  RoutesPreview,
} from "./routingContracts";

export function MessageRoutingDebug({
  routes,
  schema,
  ready,
}: {
  routes: RouteDraft[];
  schema: JsonObject | null;
  ready: boolean;
}) {
  const [sample, setSample] = useState(
    '{\n  "data": {\n    "event_type": "withdrawal",\n    "amount": 100\n  }\n}',
  );
  const [result, setResult] = useState<{
    fingerprint: string;
    value: RoutesPreview;
  }>();
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const controller = useRef<AbortController>();
  const payload: PreviewRoutesCommand = {
    sample,
    message_schema: schema,
    routes: routes.map((route) => ({
      name: route.name,
      policy_id: route.policyId,
      routing_rule: route.routingRule,
    })),
  };
  const fingerprint = JSON.stringify(payload);
  useEffect(() => () => controller.current?.abort(), []);
  const preview = async () => {
    if (pending || !ready) return;
    controller.current = new AbortController();
    setPending(true);
    setError("");
    try {
      const value = await triggerApi.previewRoutes(
        payload,
        controller.current.signal,
      );
      setResult({ fingerprint, value });
    } catch (cause) {
      if (!controller.current.signal.aborted) setError(errorMessage(cause));
    } finally {
      if (!controller.current.signal.aborted) setPending(false);
    }
  };
  const current =
    result?.fingerprint === fingerprint ? result.value : undefined;
  return (
    <section aria-label="路由调试" className="form-stack">
      <h3>消息样例与路由预览</h3>
      <p className="kafka-trigger-note">
        预览当前草稿的命中规则和目标 Workflow，不启动消费、不保存消息、不执行
        Workflow。
      </p>
      <Field label="Message 样例 JSON">
        <Textarea
          value={sample}
          rows={12}
          maxLength={1_048_576}
          onChange={(event) => setSample(event.target.value)}
        />
      </Field>
      <div>
        <Button
          variant="primary"
          disabled={!ready || pending}
          onClick={() => void preview()}
        >
          {pending ? "预览中…" : "预览路由"}
        </Button>
      </div>
      {!ready && (
        <p role="status">
          请先完成路由名称、Workflow 和匹配条件，并应用 Schema 编辑。
        </p>
      )}
      <Feedback error={error} />
      {current && (
        <div aria-live="polite">
          <p>{current.diagnostic ?? "JSON 与 Schema 校验通过"}</p>
          {current.routes.map((route, index) => (
            <div
              className="kafka-routing-preview-row"
              key={`${route.policy_id}:${index}`}
            >
              <strong>{route.name}</strong>
              <span>
                {routes.find((item) => item.policyId === route.policy_id)
                  ?.policyName ?? route.policy_id}
              </span>
              <Status
                value={route.matched ? "MATCHED" : "NOT_MATCHED"}
                label={route.matched ? "命中" : "未命中"}
                tone={route.matched ? "success" : "neutral"}
              />
            </div>
          ))}
          {current.valid_json &&
            !current.routes.some((route) => route.matched) && (
              <p>未命中任何路由：真实消费时将保存为已忽略并继续下一条。</p>
            )}
          {!current.schema_valid && (
            <p>
              JSON 或 Schema 未通过的消息即使命中，也会被对应 Workflow
              分支拒绝。
            </p>
          )}
        </div>
      )}
    </section>
  );
}
