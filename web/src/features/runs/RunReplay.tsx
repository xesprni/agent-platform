import { Reference } from "../../components/DebugMode";
/** 回放会话固定来源与幂等键；关闭只丢弃本地参数，不撤销已接受的回放。 */
import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { useNavigate } from "react-router-dom";
import { z } from "zod";
import type { components } from "../../api/generated/openapi";
import { api } from "../../api/client";
import { runSchema } from "../../api/contracts";
import { businessIdError } from "../../api/businessIdentity";
import {
  BusinessIdField,
  BusinessIdValue,
} from "../../components/BusinessIdField";
import { FormDialog } from "../../components/overlay/FormDialog";
import {
  Button,
  Input,
  Field,
  Feedback,
  JsonDetails,
  MetadataList,
} from "../../components/ui";
import { withReturnTo } from "../../hooks/useListLocation";
import { reloadConfirmedState, useMutation } from "../../hooks/useRequest";

const replayReceiptSchema = z
  .object({
    run_id: z.string().min(1),
    source_run_id: z.string(),
    status: z.string(),
  })
  .passthrough();

export function RunReplay({
  sourceRunId,
  sourceBusinessId,
  sourcePath,
  onClose,
  onDirtyChange,
}: {
  sourceRunId: string;
  sourceBusinessId: string | null;
  sourcePath: string;
  onClose: () => void;
  onDirtyChange: (dirty: boolean) => void;
}) {
  const [candidate, setCandidate] = useState("");
  const [businessId, setBusinessId] = useState("");
  const [businessAttempted, setBusinessAttempted] = useState(false);
  const [attempted, setAttempted] = useState(false);
  const [receipt, setReceipt] = useState<z.infer<typeof replayReceiptSchema>>();
  const submission = useRef<{ key: string; runId?: string }>({
    key: crypto.randomUUID(),
  });
  const live = useRef(true);
  const mutation = useMutation();
  const navigate = useNavigate();
  const dirty = !receipt && Boolean(candidate || businessId);
  useEffect(() => {
    onDirtyChange(dirty);
  }, [dirty, onDirtyChange]);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
      onDirtyChange(false);
    };
  }, [onDirtyChange]);
  async function submit() {
    setBusinessAttempted(true);
    if (!sourceBusinessId && businessIdError(businessId)) return;
    await mutation.run(async () => {
      const attempt = submission.current;
      if (!attempt.runId) {
        setAttempted(true);
        const result = await api.request("/replays", replayReceiptSchema, {
          method: "POST",
          body: {
            source_run_id: sourceRunId,
            candidate_change_id: candidate || null,
            idempotency_key: attempt.key,
            ...(!sourceBusinessId ? { business_id: businessId } : {}),
          } satisfies components["schemas"]["ReplayCommand"],
        });
        if (result.source_run_id !== sourceRunId)
          throw new Error("回放回执与源运行不匹配。");
        attempt.runId = result.run_id;
        if (!live.current) return;
        flushSync(() => {
          setReceipt(result);
          onDirtyChange(false);
        });
      }
      if (!live.current || !attempt.runId) return;
      await reloadConfirmedState(async () => {
        const result = await api.request(`/runs/${attempt.runId}`, runSchema);
        if (result.id !== attempt.runId)
          throw new Error("返回的运行身份不匹配。");
      });
      if (live.current)
        navigate(withReturnTo(`/runs/${attempt.runId}`, sourcePath));
    });
  }
  return (
    <FormDialog
      open
      title="快照回放"
      contextKey={sourceRunId}
      onClose={onClose}
      dirty={dirty}
      pending={mutation.pending}
      description="使用源运行已保存的输入与特征，不会重新采集当前外部数据。"
      footer={
        <Button
          variant="primary"
          disabled={mutation.pending}
          onClick={() => void submit()}
        >
          {receipt ? "重新读取回放运行" : "执行回放"}
        </Button>
      }
    >
      <MetadataList items={[{ label: "源运行", value: sourceRunId }]} />
      {sourceBusinessId ? (
        <MetadataList
          items={[
            {
              label: "继承业务 ID",
              value: <BusinessIdValue value={sourceBusinessId} />,
            },
          ]}
        />
      ) : (
        <BusinessIdField
          value={businessId}
          onChange={setBusinessId}
          disabled={attempted}
          error={businessAttempted ? businessIdError(businessId) : undefined}
          help="源运行未记录业务 ID。请为本次回放填写业务编号，原运行不会被修改。"
        />
      )}
      <Field label="候选变更 ID（留空复核原版本）">
        <Input
          disabled={attempted}
          value={candidate}
          onChange={(event) => setCandidate(event.target.value)}
        />
      </Field>
      {attempted && !receipt && (
        <p className="muted">
          重试保留本次参数与幂等键。关闭后可重新设置另一次回放。
        </p>
      )}
      {receipt && (
        <>
          <p role="status">
            回放已提交：
            <Reference value={receipt.run_id} />
            。重试只会读取此运行。
          </p>
          <JsonDetails title="查看回放回执" value={receipt} />
        </>
      )}
      <Feedback error={mutation.error} />
    </FormDialog>
  );
}
