/** 拒绝原因属于单一短表单；成功后重读失败不重复推进修订。 */
import { OverlayPresence } from "../../components/overlay/OverlayPresence";
import { useRef, useState } from "react";
import { type Change } from "../../api/contracts";
import {
  Button,
  Input,
  Feedback,
  Field,
  MetadataList,
} from "../../components/ui";
import { FormDialog } from "../../components/overlay/FormDialog";
import { reloadConfirmedState, useMutation } from "../../hooks/useRequest";
import { usePolicyInput } from "./PolicyDraftInputs";
import { policyApi } from "./api";
export function RejectReview({
  change,
  disabled,
  reload,
}: {
  change: Change;
  disabled: boolean;
  reload: () => void | Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button disabled={disabled} onClick={() => setOpen(true)}>
        拒绝当前审核
      </Button>
      {/* 权威重读会暂时 disabled；保留会话才能在读取失败后只重读，不再次拒绝。 */}
      <OverlayPresence>
        {open && (
          <RejectForm
            change={change}
            disabled={disabled}
            reload={reload}
            onClose={() => setOpen(false)}
          />
        )}
      </OverlayPresence>
    </>
  );
}
function RejectForm({
  change,
  disabled,
  reload,
  onClose,
}: {
  change: Change;
  disabled: boolean;
  reload: () => void | Promise<void>;
  onClose: () => void;
}) {
  const [reason, setReason] = useState("");
  const [submitted, setSubmitted] = useState(false);
  const completed = useRef(false);
  const mutation = useMutation();
  const dirty = !submitted && Boolean(reason);
  usePolicyInput(dirty, false);
  return (
    <FormDialog
      open
      title="拒绝当前审核"
      contextKey={`${change.id}:${change.revision}`}
      dirty={dirty}
      pending={mutation.pending}
      onClose={onClose}
      description="拒绝将撤销当前检查与批准，推进修订并退回草稿。"
      footer={
        <Button
          disabled={
            disabled || mutation.pending || (!submitted && !reason.trim())
          }
          onClick={() =>
            void mutation.run(async () => {
              if (!completed.current) {
                await policyApi.action(change.id, "reject", {
                  expected_revision: change.revision,
                  reason,
                });
                completed.current = true;
                setSubmitted(true);
              }
              await reloadConfirmedState(reload);
              onClose();
            })
          }
        >
          {submitted ? "重新读取状态" : "拒绝并退回草稿"}
        </Button>
      }
    >
      <MetadataList
        items={[
          { label: "候选", value: change.id },
          { label: "修订", value: change.revision },
        ]}
      />
      <Field label="拒绝原因">
        <Input
          required
          maxLength={2000}
          disabled={disabled || mutation.pending || submitted}
          value={reason}
          onChange={(event) => setReason(event.target.value)}
        />
      </Field>
      <Feedback error={mutation.error} />
    </FormDialog>
  );
}
