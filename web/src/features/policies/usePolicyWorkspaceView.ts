/** 显式URL优先，缺省入口恢复身份/策略偏好；不修改候选深链或浏览器历史。 */
import { useEffect, useState } from "react";
import { useAuth } from "../auth/AuthProvider";
import { PolicyWorkspacePreferences } from "./policyWorkspacePreferences";
import { PolicyWorkspaceNavigation } from "./workspaceNavigation";

export function usePolicyWorkspaceView(
  policyId: string,
  search: string,
): string {
  const { user, can } = useAuth();
  const scope = PolicyWorkspacePreferences.scope(user, policyId);
  const [initial] = useState(() => ({
    scope,
    view: PolicyWorkspacePreferences.read(scope).view,
  }));
  const savedView =
    initial.scope === scope
      ? initial.view
      : PolicyWorkspacePreferences.read(scope).view;
  const candidate = new URLSearchParams(search).has("view")
    ? PolicyWorkspaceNavigation.view(search)
    : (savedView ?? PolicyWorkspaceNavigation.defaultView);
  const view =
    candidate === "assistant" && !can("execute")
      ? PolicyWorkspaceNavigation.defaultView
      : candidate;
  useEffect(() => {
    PolicyWorkspacePreferences.remember(scope, { view });
  }, [scope, view]);
  return view;
}
