/** 本人安全入口；资料只读，密码、MFA与会话各自拥有独立表单状态。 */
import { UnsavedChangesGuard } from "../../components/overlay/UnsavedChangesGuard";
import { useState } from "react";
import { PageHeader, Panel, MetadataList, Tabs } from "../../components/ui";
import { useAuth } from "../auth/AuthProvider";
import { localTime } from "../management/shared";
import { PasswordForm } from "./PasswordForm";
import { MfaPanel } from "./MfaPanel";
import { SessionsPanel } from "./SessionsPanel";
import "../management/management.css";
export function PersonalSecurityPage() {
  const auth = useAuth();
  const [dirty, setDirty] = useState({ password: false, mfa: false });
  const [tab, setTab] = useState("password");
  const [visited, setVisited] = useState(new Set(["password"]));
  const selectTab = (next: string) => {
    setTab(next);
    setVisited((current) => new Set([...current, next]));
  };
  return (
    <div className="management-content">
      <UnsavedChangesGuard
        dirty={dirty.password || dirty.mfa}
        resourceKey="personal-security"
        resourceName="个人安全表单"
      />
      <PageHeader
        title="个人安全"
        description="管理本人密码、验证器和设备会话。"
      />
      <Panel>
        <MetadataList
          items={[
            { label: "账号", value: auth.user?.username },
            {
              label: "账号类型",
              value:
                (auth.user?.is_admin ?? auth.can("accounts.manage"))
                  ? "管理员"
                  : "普通账号",
            },
            { label: "固定会话截止", value: localTime(auth.sessionExpiresAt) },
          ]}
        />
        <Tabs
          value={tab}
          onChange={selectTab}
          items={[
            { value: "password", label: "密码" },
            { value: "mfa", label: "MFA" },
            { value: "sessions", label: "设备会话" },
          ]}
        />
        <section hidden={tab !== "password"}>
          <PasswordForm
            onEnroll={() => selectTab("mfa")}
            onDirty={(value) =>
              setDirty((current) => ({ ...current, password: value }))
            }
          />
        </section>
        {visited.has("mfa") && (
          <section hidden={tab !== "mfa"}>
            <MfaPanel
              onDirty={(value) =>
                setDirty((current) => ({ ...current, mfa: value }))
              }
            />
          </section>
        )}
        {tab === "sessions" && <SessionsPanel />}
      </Panel>
    </div>
  );
}
