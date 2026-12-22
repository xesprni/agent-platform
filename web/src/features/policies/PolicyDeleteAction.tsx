/** 策略删除只绑定所见生效指针；没有策略revision时不伪造修订号。 */
import { ResourceDeleteAction } from "../resource-management/ResourceDeleteAction";
import { useAuth } from "../auth/AuthProvider";
import { policyApi } from "./api";

interface PolicyDeleteActionProps {
  policy: {
    id: string;
    name: string;
    active_version: number | null;
    deleted_at?: string | null;
  };
  reload: () => Promise<void>;
  disabled?: boolean;
}
export function PolicyDeleteAction({
  policy,
  reload,
  disabled = false,
}: PolicyDeleteActionProps) {
  const auth = useAuth();
  return (
    <ResourceDeleteAction
      kind="policy"
      label="策略"
      target={{
        ...policy,
        version:
          policy.active_version === null
            ? "未发布"
            : `v${policy.active_version}`,
      }}
      allowed={auth.can("read") && auth.can("edit") && !disabled}
      remove={(reason) =>
        policyApi.remove(policy.id, {
          expected_active_version: policy.active_version,
          reason,
        })
      }
      read={() => policyApi.detail(policy.id)}
      reload={reload}
    />
  );
}
