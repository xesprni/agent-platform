import { useRef, useState } from "react";
import type { z } from "zod";
import type { policySchema } from "../../api/contracts";
type Policy = z.infer<typeof policySchema>;
import { ApiError } from "../../api/client";
import { Button, ConfirmationDialog } from "../../components/ui";
import { reloadConfirmedState } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import {
  WorkflowDomainField,
  type WorkflowDomain,
} from "./WorkflowDomainField";
import { workflowManagementApi } from "./workflowManagementApi";

export function WorkflowDomainAction({
  policy,
  reload,
}: {
  policy: Policy;
  reload: () => Promise<void>;
}) {
  const editable = useAuth().can("edit");
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState<WorkflowDomain | "">("");
  const [openingDomain, setOpeningDomain] = useState<WorkflowDomain | null>(
    null,
  );
  const [needsRefresh, setNeedsRefresh] = useState(false);
  const applied = useRef(false);

  if (!editable) return null;
  function edit() {
    setOpeningDomain(policy.business_domain ?? null);
    setSelected(policy.business_domain ?? "");
    setNeedsRefresh(false);
    applied.current = false;
    setOpen(true);
  }
  const save = async () => {
    if (!needsRefresh && !applied.current) {
      if (!selected || !editable)
        throw new Error("请选择业务域并确认编辑权限。");
      try {
        await workflowManagementApi.domain(policy.id, {
          business_domain: selected,
          expected_business_domain: openingDomain,
        });
        applied.current = true;
      } catch (cause) {
        if (cause instanceof ApiError && cause.status === 409) {
          setNeedsRefresh(true);
          throw new Error(
            "业务域已由其他人更改。请刷新列表，再按最新归属重新选择。",
          );
        }
        throw cause;
      }
    }
    if (needsRefresh) await reload();
    else await reloadConfirmedState(reload);
  };
  return (
    <>
      <Button data-action-tone="info" onClick={edit}>
        设置业务域
      </Button>
      <ConfirmationDialog
        open={open}
        contextKey={policy.id}
        title="设置业务域"
        description={policy.name}
        confirmLabel={
          needsRefresh || applied.current ? "刷新列表" : "保存业务域"
        }
        confirmDisabled={
          !needsRefresh &&
          !applied.current &&
          (!selected || selected === openingDomain)
        }
        onConfirm={save}
        onClose={() => setOpen(false)}
      >
        <WorkflowDomainField
          label="目标业务域"
          value={selected}
          onChange={setSelected}
          disabled={needsRefresh || applied.current}
        />
      </ConfirmationDialog>
    </>
  );
}
