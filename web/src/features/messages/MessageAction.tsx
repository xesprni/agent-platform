import { DiagnosticText } from "../../components/DebugMode";
/** 一次操作固定参数与幂等键；取得持久回执后只重读，不再次提交。 */
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import type { components } from "../../api/generated/openapi";
import {
  Button,
  Feedback,
  Field,
  Input,
  JsonDetails,
  Select,
} from "../../components/ui";
import { FormDialog } from "../../components/overlay/FormDialog";
import { reloadConfirmedState, useMutation } from "../../hooks/useRequest";
import { withReturnTo } from "../../hooks/useListLocation";
import { useSourceBusinessIdentity } from "../../hooks/useSourceBusinessIdentity";
import { businessIdError } from "../../api/businessIdentity";
import {
  BusinessIdField,
  BusinessIdValue,
} from "../../components/BusinessIdField";
import {
  type KafkaMessage,
  type MessageOperation,
  type MessageRoute,
  messageOperationSchema,
} from "./contracts";

export type MessageActionKind = "retry" | "reprocess" | "replay";
const actionLabels: Record<MessageActionKind, string> = {
  retry: "重试提交",
  reprocess: "重新处理",
  replay: "快照回放",
};
const actionDescriptions: Record<MessageActionKind, string> = {
  retry:
    "使用已保存的消息重新提交。非法原文不会自动修复，已接受的请求继续关联原运行。",
  reprocess:
    "创建新的正式运行，重新采集所需数据，并按固定输出配置投递结果；原运行和证据保留。",
  replay: "只使用源运行的历史输入与快照进行复核，不重新取数，也不向下游输出。",
};
interface Props {
  message: KafkaMessage;
  action: MessageActionKind;
  source: string;
  reload: () => Promise<void>;
  onClose: () => void;
  route?: MessageRoute;
}
export function MessageAction({
  message,
  action,
  source,
  reload,
  onClose,
  route,
}: Props) {
  const [version, setVersion] = useState<"ORIGINAL" | "CURRENT">("ORIGINAL");
  const [candidate, setCandidate] = useState("");
  const [businessId, setBusinessId] = useState("");
  const [businessAttempted, setBusinessAttempted] = useState(false);
  const sourceIdentity = useSourceBusinessIdentity(
    action === "retry" ? null : (route?.run_id ?? message.run_id),
  );
  const inheritedBusinessId = sourceIdentity.data?.businessId;
  const explicitBusinessId = action !== "retry" && !inheritedBusinessId;
  const [attempted, setAttempted] = useState(false);
  const [receipt, setReceipt] = useState<MessageOperation>();
  const submission = useRef<{ key: string; receipt?: MessageOperation }>({
    key: crypto.randomUUID(),
  });
  const live = useRef(true);
  const mutation = useMutation();
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);
  const submit = () => {
    if (message.routing_mode === "TRIGGER" && !route) return;
    setBusinessAttempted(true);
    if (
      action !== "retry" &&
      !receipt &&
      (sourceIdentity.loading ||
        sourceIdentity.error ||
        (explicitBusinessId && businessIdError(businessId)))
    )
      return;
    return mutation.run(async () => {
      const current = submission.current;
      if (!current.receipt) {
        setAttempted(true);
        const body =
          action === "reprocess"
            ? ({
                idempotency_key: current.key,
                version_mode: version,
                ...(explicitBusinessId ? { business_id: businessId } : {}),
              } satisfies components["schemas"]["MessageReprocessCommand"])
            : action === "replay"
              ? ({
                  idempotency_key: current.key,
                  ...(candidate ? { candidate_change_id: candidate } : {}),
                  ...(explicitBusinessId ? { business_id: businessId } : {}),
                } satisfies components["schemas"]["MessageReplayCommand"])
              : ({
                  idempotency_key: current.key,
                } satisfies components["schemas"]["MessageOperationCommand"]);
        const response = await api.request(
          `/kafka/messages/${encodeURIComponent(message.id)}${route ? `/routes/${encodeURIComponent(route.id)}` : ""}/${action}`,
          messageOperationSchema,
          { method: "POST", body },
        );
        if (response.message_id !== message.id)
          throw new Error("操作回执与当前消息不一致。");
        if (route && response.route_id !== route.id)
          throw new Error("操作回执与当前策略分支不一致。");
        current.receipt = response;
        if (live.current) setReceipt(response);
      }
      if (live.current) await reloadConfirmedState(reload);
    }, "已读取服务端操作回执。");
  };
  return (
    <FormDialog
      open
      title={`${actionLabels[action]}${route ? ` · ${route.policy_name}` : ""}`}
      cancelLabel={receipt ? "关闭" : "取消"}
      description={actionDescriptions[action]}
      contextKey={`${message.id}:${route?.id ?? "legacy"}:${action}`}
      pending={mutation.pending}
      dirty={
        !attempted &&
        (version !== "ORIGINAL" || Boolean(candidate || businessId))
      }
      onClose={onClose}
      footer={
        <Button
          variant="primary"
          disabled={
            mutation.pending ||
            (message.routing_mode === "TRIGGER" && !route) ||
            (!receipt &&
              action !== "retry" &&
              (sourceIdentity.loading || Boolean(sourceIdentity.error)))
          }
          onClick={() => void submit()}
        >
          {receipt
            ? "重新读取消息状态"
            : attempted
              ? "重试本次请求"
              : `确认${actionLabels[action]}`}
        </Button>
      }
    >
      <p>
        消息：{message.topic} · {message.partition}:{message.offset}
      </p>
      {route && (
        <p>
          策略：{route.policy_name} · 触发器 {route.trigger_name} r
          {route.trigger_revision}。本次只处理此策略。
        </p>
      )}
      {action !== "retry" &&
        (sourceIdentity.loading ? (
          <p role="status">正在读取源运行业务 ID…</p>
        ) : sourceIdentity.error ? (
          <>
            <Feedback error={sourceIdentity.error} />
            <Button onClick={sourceIdentity.reload}>重新读取源运行</Button>
          </>
        ) : inheritedBusinessId ? (
          <p>
            继承业务 ID：
            <BusinessIdValue value={inheritedBusinessId} />
          </p>
        ) : (
          <BusinessIdField
            value={businessId}
            onChange={setBusinessId}
            disabled={attempted}
            error={businessAttempted ? businessIdError(businessId) : undefined}
            help="源运行未记录编号，必须为本次新执行填写；原运行和原消息不会被修改。"
          />
        ))}
      {action === "reprocess" && (
        <Field label="执行版本">
          <Select
            value={version}
            disabled={attempted}
            onChange={(event) =>
              setVersion(
                event.target.value === "CURRENT" ? "CURRENT" : "ORIGINAL",
              )
            }
          >
            <option value="ORIGINAL">原运行固定版本</option>
            <option value="CURRENT">当前已发布版本</option>
          </Select>
        </Field>
      )}
      {action === "replay" && (
        <Field label="候选变更 ID（留空使用原版本）">
          <Input
            value={candidate}
            disabled={attempted}
            onChange={(event) => setCandidate(event.target.value)}
          />
        </Field>
      )}
      {attempted && !receipt && <p>本次请求参数已固定，重试使用同一幂等键。</p>}
      {receipt && (
        <div role="status">
          <p>
            {receipt.status === "ACCEPTED" ? (
              "操作已接受。"
            ) : (
              <DiagnosticText
                value={`操作未完成：${receipt.error_code ?? receipt.status}。关闭后可发起新的操作。`}
              />
            )}
          </p>
          {receipt.run_id && (
            <Link
              to={withReturnTo(
                `/runs/${encodeURIComponent(receipt.run_id)}`,
                source,
              )}
            >
              查看本次运行证据
            </Link>
          )}
          <JsonDetails title="操作回执" value={receipt} />
        </div>
      )}
      <Feedback error={mutation.error} />
    </FormDialog>
  );
}
