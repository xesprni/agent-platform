/** 应用详情只维护基本资料与绑定凭证；一次秘密由详情父级持有。 */
import { useCallback, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../../api/client";
import { useRequest } from "../../hooks/useRequest";
import { useReturnTo } from "../../hooks/useListLocation";
import {
  Tabs,
  TaskPage,
  Panel,
  Loading,
  MetadataList,
  CodeBlock,
} from "../../components/ui";
import { useAuth } from "../auth/AuthProvider";
import {
  PermissionBoundary,
  identityKey,
  localTime,
  SecretDialog,
  type OneTimeSecret,
} from "../management/shared";
import { useTaskSections } from "../management/useTaskSections";
import { ApplicationProfile } from "./ApplicationProfile";
import { UnsavedChangesGuard } from "../../components/overlay/UnsavedChangesGuard";
import { applicationSchema, type Application } from "./contracts";
import { ApplicationCredentials } from "./ApplicationCredentials";
import "./applications.css";

export function ApplicationDetailPage() {
  const auth = useAuth();
  const { id = "" } = useParams();
  return (
    <PermissionBoundary permission="applications.read">
      <Detail key={`${identityKey(auth.user)}:${id}`} id={id} />
    </PermissionBoundary>
  );
}

function Detail({ id }: { id: string }) {
  const [secret, setSecret] = useState<OneTimeSecret | null>(null);
  const sections = useTaskSections("credentials");
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(`/applications/${id}`, applicationSchema, { signal }),
      [id],
    ),
  );
  const back = useReturnTo("/system/applications");
  return (
    <TaskPage
      title={query.data?.name ?? "应用凭证"}
      backTo={back}
      layout="workspace"
      scroll="delegated"
    >
      <Panel className="application-editor-panel">
        <Loading {...query} retry={query.reload} />
        {query.data && (
          <Editor
            key={query.data.id}
            application={query.data}
            sections={sections}
            reload={query.reloadAsync}
            onSecret={setSecret}
            refreshing={query.loading}
          />
        )}
        <SecretDialog secret={secret} onClose={() => setSecret(null)} />
      </Panel>
    </TaskPage>
  );
}

function Editor({
  application,
  reload,
  onSecret,
  refreshing,
  sections,
}: {
  application: Application;
  reload: () => Promise<void>;
  onSecret: (secret: OneTimeSecret) => void;
  refreshing: boolean;
  sections: ReturnType<typeof useTaskSections>;
}) {
  const auth = useAuth();
  const { tab, visited, select } = sections;
  const [credentialDirty, setCredentialDirty] = useState(false);
  const [profileDirty, setProfileDirty] = useState(false);
  const disabled = !auth.can("applications.manage") || refreshing;
  const disabledReason = !auth.can("applications.manage")
    ? "当前账号没有应用管理权限。"
    : refreshing
      ? "正在核验应用状态，请稍候。"
      : undefined;
  return (
    <div className="management-content application-editor">
      <UnsavedChangesGuard
        dirty={profileDirty || credentialDirty}
        resourceKey={`${application.id}:${application.revision}`}
        resourceName={profileDirty ? "应用信息修改" : "尚未提交的凭证输入"}
        leavePrompt={
          profileDirty
            ? undefined
            : {
                title: "离开并清空凭证输入？",
                description:
                  "离开会清空本地表单输入。已发送的请求仍需核验，离开不会撤回请求或禁用已有凭证。",
                confirmLabel: "清空输入并离开",
              }
        }
      />
      <MetadataList
        items={[
          { label: "应用编号", value: application.id },
          { label: "状态", value: application.enabled ? "启用" : "停用" },
          { label: "最近调用", value: localTime(application.last_used_at) },
        ]}
      />
      <Tabs
        value={tab}
        onChange={select}
        items={[
          { value: "credentials", label: "凭证" },
          { value: "profile", label: "应用信息" },
          { value: "integration", label: "调用说明" },
        ]}
      />
      <section
        className="application-editor-section"
        hidden={tab !== "credentials"}
      >
        <ApplicationCredentials
          application={application}
          disabled={disabled || !application.enabled}
          disabledReason={
            disabledReason ??
            (!application.enabled
              ? "应用已停用，不能颁发或禁用凭证。"
              : undefined)
          }
          reload={reload}
          onDirty={setCredentialDirty}
          onSecret={onSecret}
        />
      </section>
      {visited.has("profile") && (
        <section
          className="application-editor-section"
          hidden={tab !== "profile"}
        >
          <ApplicationProfile
            application={application}
            disabled={disabled}
            disabledReason={disabledReason}
            reload={reload}
            onDirty={setProfileDirty}
          />
        </section>
      )}
      {tab === "integration" && (
        <section className="application-integration-section">
          <h3>使用应用凭证调用接口</h3>
          <p>
            凭证长期有效，禁用后立即拒绝后续请求。将凭证保存在服务端，通过
            Bearer 请求头传递，不放入 URL 或浏览器持久存储。
          </p>
          <CodeBlock
            language="text"
            text={
              "Authorization: Bearer <应用凭证>\n\nPOST /rpc-api/riskcenter/policies/<policy_id>/evaluations\nGET /rpc-api/riskcenter/evaluations\nGET /rpc-api/riskcenter/evaluations/<run_id>"
            }
          />
          <p>凭证仅用于 /rpc-api/riskcenter 接口，结果查询只返回本应用的正式运行。</p>
          {auth.can("security.audit.read") && (
            <Link
              to={`/system/security/audits?application_id=${encodeURIComponent(application.id)}`}
            >
              查看此应用的调用记录
            </Link>
          )}
        </section>
      )}
    </div>
  );
}
