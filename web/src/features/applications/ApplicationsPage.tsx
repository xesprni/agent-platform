/** 应用目录与新建表单；每个应用由服务端建立专用service主体。 */
import type { CreateApplicationRequest } from "./requests";
import { useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { listSchema } from "../../api/contracts";
import {
  PageHeader,
  Panel,
  DataTable,
  TaskPage,
  Field,
  Input,
  Textarea,
} from "../../components/ui";
import { useAuth } from "../auth/AuthProvider";
import {
  PermissionBoundary,
  useDirectory,
  DirectoryState,
  DirectoryPagination,
  localTime,
} from "../management/shared";
import { ManagedForm } from "../management/ManagedForm";
import { withReturnTo, useReturnTo } from "../../hooks/useListLocation";
import { UnsavedChangesGuard } from "../../components/overlay/UnsavedChangesGuard";
import { api } from "../../api/client";
import { applicationSchema } from "./contracts";
export function ApplicationsPage() {
  return (
    <PermissionBoundary permission="applications.read">
      <Directory />
    </PermissionBoundary>
  );
}
function Directory() {
  const auth = useAuth();
  const query = useDirectory("/applications", applicationSchema);
  const location = useLocation();
  const source = location.pathname + location.search;
  return (
    <div className="management-content">
      <PageHeader
        title="应用接入"
        description="管理与应用绑定的长期调用凭证，可随时禁用。"
        actions={
          auth.can("applications.manage") && (
            <Link
              className="ui-button ui-button--primary"
              to={withReturnTo("/system/applications/new", source)}
            >
              登记应用
            </Link>
          )
        }
      />
      <Panel>
        <DirectoryState query={query} />
        {query.data && (
          <DataTable label="外部应用目录">
            <thead>
              <tr>
                <th>应用</th>
                <th>状态</th>
                <th>凭据</th>
                <th>最近调用</th>
              </tr>
            </thead>
            <tbody>
              {query.data.items.map((app) => (
                <tr key={app.id}>
                  <td>
                    <Link
                      to={withReturnTo(`/system/applications/${app.id}`, source)}
                    >
                      {app.name}
                    </Link>
                  </td>
                  <td>{app.enabled ? "启用" : "停用"}</td>
                  <td>共 {app.credential_total} 把凭据</td>
                  <td>{localTime(app.last_used_at)}</td>
                </tr>
              ))}
            </tbody>
          </DataTable>
        )}
        <DirectoryPagination query={query} />
      </Panel>
    </div>
  );
}
export function ApplicationCreatePage() {
  return (
    <PermissionBoundary permission="applications.manage">
      <Create />
    </PermissionBoundary>
  );
}
function Create() {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [operation] = useState(() => crypto.randomUUID());
  const [created, setCreated] = useState("");
  const createdId = useRef("");
  const [verification, setVerification] = useState<string[]>([]);
  const back = useReturnTo("/system/applications");
  return (
    <TaskPage title="登记外部应用" backTo={back}>
      <Panel>
        <UnsavedChangesGuard
          dirty={!created && Boolean(name || description)}
          resourceKey="new-application"
          resourceName="新应用"
        />
        <ManagedForm
          label="登记应用"
          action={async () => {
            const value = await api.request(
              "/applications",
              applicationSchema,
              {
                method: "POST",
                body: {
                  name,
                  description,
                  operation_id: operation,
                } satisfies CreateApplicationRequest,
              },
            );
            createdId.current = value.id;
            setCreated(value.id);
          }}
          verify={async () => {
            if (createdId.current)
              await api.request(
                `/applications/${createdId.current}`,
                applicationSchema,
              );
            else {
              const page = await api.request(
                "/applications?limit=25&offset=0",
                listSchema(applicationSchema),
              );
              setVerification(page.items.map((item) => item.name));
            }
          }}
        >
          <Field label="应用名称">
            <Input
              required
              maxLength={120}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </Field>
          <Field label="用途说明">
            <Textarea
              required
              maxLength={1000}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </Field>
          <p>登记后即可颁发与此应用绑定的长期凭证，仅用于 /rpc-api/riskcenter 接口。</p>
        </ManagedForm>
        {created && (
          <Link
            className="ui-button ui-button--primary"
            to={`/system/applications/${created}`}
          >
            颁发应用凭证
          </Link>
        )}
        {verification.length > 0 && (
          <p role="status">
            最新目录核验：{verification.join("、")}
            。请从应用目录核对对象，不要重复登记。
          </p>
        )}
      </Panel>
    </TaskPage>
  );
}
