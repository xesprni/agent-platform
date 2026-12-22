/** 人工账号目录：服务端筛选与分页，不借普通read开放管理读取。 */
import { useState } from "react";
import { Link, useLocation, useSearchParams } from "react-router-dom";
import {
  DataTable,
  PageHeader,
  Panel,
  Input,
  Field,
  Select,
  Button,
} from "../../components/ui";
import { useAuth } from "../auth/AuthProvider";
import {
  PermissionBoundary,
  useDirectory,
  DirectoryState,
  DirectoryPagination,
  localTime,
  identityKey,
} from "../management/shared";
import { withReturnTo } from "../../hooks/useListLocation";
import { accountSchema } from "./contracts";
import "../management/management.css";
export function AccountsPage() {
  const auth = useAuth();
  return (
    <PermissionBoundary permission="accounts.read">
      <Directory key={identityKey(auth.user)} />
    </PermissionBoundary>
  );
}
function Directory() {
  const auth = useAuth();
  const location = useLocation();
  const [params, setParams] = useSearchParams();
  const [search, setSearch] = useState(params.get("search") ?? "");
  const filters = new URLSearchParams();
  for (const key of ["search", "enabled", "mfa_enabled", "is_admin"]) {
    const value = params.get(key);
    if (value) filters.set(key, value);
  }
  const query = useDirectory("/accounts", accountSchema, `&${filters}`);
  const apply = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    next.delete("page");
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next);
  };
  const source = location.pathname + location.search;
  return (
    <div className="management-content">
      <PageHeader
        title="账号管理"
        description="管理管理员与普通账号、启停及密码恢复。"
        actions={
          auth.can("accounts.manage") && (
            <Link
              className="ui-button ui-button--primary"
              to={withReturnTo("/system/accounts/new", source)}
            >
              开通账号
            </Link>
          )
        }
      />
      <Panel>
        <form
          className="management-filters filter-bar list-filters"
          onSubmit={(event) => {
            event.preventDefault();
            apply("search", search);
          }}
        >
          <Field label="搜索账号">
            <Input
              value={search}
              onChange={(event) => setSearch(event.target.value)}
            />
          </Field>
          <Field label="账号状态">
            <Select
              value={params.get("enabled") ?? ""}
              onChange={(event) => apply("enabled", event.target.value)}
            >
              <option value="">全部</option>
              <option value="true">启用</option>
              <option value="false">停用</option>
            </Select>
          </Field>
          <Field label="账号类型">
            <Select
              value={params.get("is_admin") ?? ""}
              onChange={(event) => apply("is_admin", event.target.value)}
            >
              <option value="">全部</option>
              <option value="true">管理员</option>
              <option value="false">普通账号</option>
            </Select>
          </Field>
          <Field label="MFA 状态">
            <Select
              value={params.get("mfa_enabled") ?? ""}
              onChange={(event) => apply("mfa_enabled", event.target.value)}
            >
              <option value="">全部</option>
              <option value="true">已启用</option>
              <option value="false">未启用</option>
            </Select>
          </Field>
          <div className="list-filters__actions">
            <Button type="submit">搜索</Button>
            <Button onClick={query.reload}>刷新</Button>
          </div>
        </form>
        <DirectoryState query={query} />
        {query.data && (
          <DataTable label="人工账号目录" fixedColumns="first">
            <thead>
              <tr>
                <th>账号</th>
                <th>显示名</th>
                <th>状态</th>
                <th>账号类型</th>
                <th>MFA</th>
                <th>最近登录</th>
              </tr>
            </thead>
            <tbody>
              {query.data.items.map((account) => (
                <tr key={account.id}>
                  <td>
                    <Link
                      to={withReturnTo(
                        `/system/accounts/${account.id}`,
                        source,
                      )}
                    >
                      {account.username}
                    </Link>
                  </td>
                  <td>{account.display_name}</td>
                  <td>
                    {!account.enabled
                      ? "已停用"
                      : account.credential_state === "INVITED"
                        ? "待激活"
                        : account.credential_state === "RESET_REQUIRED"
                          ? "需重设密码"
                          : "正常"}
                  </td>
                  <td>{account.is_admin ? "管理员" : "普通账号"}</td>
                  <td>{account.mfa_enabled ? "已启用" : "未启用"}</td>
                  <td>{localTime(account.last_login_at)}</td>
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
