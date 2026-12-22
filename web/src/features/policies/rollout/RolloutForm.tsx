/** 每次确认绑定所见候选或灰度回执，写入成功后重试只刷新状态。 */
import { useEffect, useRef, useState } from "react";
import {
  Button,
  Field,
  Feedback,
  FormDialog,
  Input,
} from "../../../components/ui";
import { reloadConfirmedState, useMutation } from "../../../hooks/useRequest";
import { RolloutShares } from "../../../api/policyTraffic";
import { rolloutApi, type RolloutAction, type RolloutOverview } from "./api";

export const rolloutLabels = {
  start: "开始灰度",
  adjust: "调整比例",
  stop: "停止灰度",
  promote: "全量发布",
} satisfies Record<RolloutAction, string>;

export type RolloutEdit =
  | { action: "start"; changeId: string; revision: number; stable: number }
  | { action: Exclude<RolloutAction, "start">; rollout: RolloutOverview };

interface Props {
  policyId: string;
  edit: RolloutEdit;
  reload: () => Promise<void>;
  close: () => void;
  onDirtyChange: (dirty: boolean) => void;
}

export function RolloutForm({
  policyId,
  edit,
  reload,
  close,
  onDirtyChange,
}: Props) {
  const mutation = useMutation();
  const initial =
    edit.action === "adjust"
      ? String(RolloutShares.percent(edit.rollout.basis_points))
      : "";
  const [percent, setPercent] = useState(initial);
  const [reason, setReason] = useState("");
  const [submitted, setSubmitted] = useState(false);
  const receipt = useRef(false);
  const attempt = useRef<{ signature: string; key: string }>();
  const needsShare = edit.action === "start" || edit.action === "adjust";
  const share = RolloutShares.parse(percent);
  const dirty = !submitted && (percent !== initial || reason !== "");
  const valid =
    (!needsShare || share !== null) &&
    (edit.action === "start" || Boolean(reason.trim()));
  const title = rolloutLabels[edit.action];
  useEffect(() => {
    onDirtyChange(dirty);
    return () => onDirtyChange(false);
  }, [dirty, onDirtyChange]);

  async function submit() {
    if (!receipt.current) {
      const signature = JSON.stringify([edit, share, reason]);
      if (attempt.current?.signature !== signature)
        attempt.current = { signature, key: crypto.randomUUID() };
      const key = attempt.current.key;
      if (edit.action === "start") {
        if (share === null) return;
        await rolloutApi.start(edit.changeId, {
          expected_revision: edit.revision,
          basis_points: share,
          idempotency_key: key,
        });
      } else {
        await rolloutApi.update(policyId, {
          action: edit.action,
          expected_revision_id: edit.rollout.revision_id,
          reason: reason.trim(),
          idempotency_key: key,
          ...(edit.action === "adjust" ? { basis_points: share } : {}),
        });
      }
      receipt.current = true;
      setSubmitted(true);
    }
    await reloadConfirmedState(reload);
    close();
  }

  const baseline =
    edit.action === "start" ? edit.stable : edit.rollout.stable_version;
  const description =
    edit.action === "start"
      ? `候选修订 ${edit.revision} 将按主体分流，其余线上请求继续使用 v${baseline}。`
      : edit.action === "stop"
        ? `后续线上请求全部使用稳定版 v${baseline}，已受理运行使用原版本。`
        : edit.action === "promote"
          ? `v${edit.rollout.candidate_version} 将成为稳定版，后续线上请求和跟随生效版本的计划使用该版本。`
          : `调整 v${edit.rollout.candidate_version} 的主体覆盖比例，其余主体使用 v${baseline}。`;
  return (
    <FormDialog
      open
      title={title}
      description={description}
      dirty={dirty}
      pending={mutation.pending}
      onClose={close}
      footer={
        <Button
          variant="primary"
          disabled={mutation.pending || (!valid && !submitted)}
          onClick={() => void mutation.run(submit)}
        >
          {submitted ? "重新读取状态" : `确认${title}`}
        </Button>
      }
    >
      <fieldset disabled={mutation.pending || submitted}>
        {needsShare && (
          <Field label="灰度流量（%）">
            <Input
              value={percent}
              inputMode="decimal"
              placeholder="例如 5"
              onChange={(event) => setPercent(event.target.value)}
            />
          </Field>
        )}
        {needsShare && percent !== "" && share === null && (
          <p role="alert">请输入 0.01 至 99.99 之间的百分比，最多两位小数。</p>
        )}
        {edit.action !== "start" && (
          <Field label="操作原因">
            <Input
              value={reason}
              maxLength={2000}
              onChange={(event) => setReason(event.target.value)}
            />
          </Field>
        )}
      </fieldset>
      <Feedback error={mutation.error} />
    </FormDialog>
  );
}
