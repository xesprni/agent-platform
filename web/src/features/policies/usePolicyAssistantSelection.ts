/** 只记住协作Agent公开编号；恢复资格始终读取服务端当前生效授权。 */
import { useCallback, useState } from "react";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";
import { useRequest } from "../../hooks/useRequest";
import { agentSummarySchema, type AgentSummary } from "../agents/types";
import { useAuth } from "../auth/AuthProvider";
import { PolicyWorkspacePreferences } from "./policyWorkspacePreferences";

interface AssistantSelection {
  scope: string;
  profileId: string;
  confirmed?: AgentSummary;
}

/** 按身份与策略隔离；候选修订变化沿用Agent偏好，具体会话仍由AgentChat精确隔离。 */
export function usePolicyAssistantSelection(policyId: string) {
  const { user } = useAuth();
  const scope = PolicyWorkspacePreferences.scope(user, policyId);
  const [selection, setSelection] = useState<AssistantSelection>(() => ({
    scope,
    profileId: PolicyWorkspacePreferences.read(scope).profileId ?? "",
  }));
  const profileId =
    selection.scope === scope
      ? selection.profileId
      : (PolicyWorkspacePreferences.read(scope).profileId ?? "");
  const confirmed = selection.scope === scope ? selection.confirmed : undefined;
  const query = useRequest(
    useCallback(
      async (signal: AbortSignal) => {
        if (!profileId || confirmed)
          return { scope, profileId, profile: confirmed };
        const search = new URLSearchParams({
          policy_id: policyId,
          profile_id: profileId,
          offset: "0",
          limit: "1",
        });
        const result = await api.request(
          `/agents?${search}`,
          listSchema(agentSummarySchema),
          { signal },
        );
        return {
          scope,
          profileId,
          profile: result.items.find((item) => item.id === profileId),
        };
      },
      [scope, policyId, profileId, confirmed],
    ),
  );
  const restored =
    query.data?.scope === scope && query.data.profileId === profileId
      ? query.data.profile
      : undefined;
  const selected =
    confirmed ?? (!query.loading && !query.error ? restored : undefined);
  const select = (profile: AgentSummary) => {
    PolicyWorkspacePreferences.remember(scope, { profileId: profile.id });
    setSelection({ scope, profileId: profile.id, confirmed: profile });
  };
  return {
    selected,
    select,
    query,
    unavailable: Boolean(
      profileId && !selected && !query.loading && !query.error,
    ),
  };
}
