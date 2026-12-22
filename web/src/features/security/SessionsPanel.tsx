/** 本人设备目录按服务端分页；单个撤销和全部退出使用站内确认。 */
import { useState } from "react";
import { z } from "zod";
import { Button, ConfirmationDialog, DataTable } from "../../components/ui";
import { sessionSchema } from "../auth/contracts";
import { authRequest, resetSession } from "../auth/session";
import { api } from "../../api/client";
import {
  useDirectory,
  DirectoryState,
  DirectoryPagination,
  localTime,
} from "../management/shared";
export function SessionsPanel() {
  const query = useDirectory("/auth/sessions", sessionSchema);
  const [selected, setSelected] = useState<{
    id: string;
    current: boolean;
  } | null>(null);
  const [sent, setSent] = useState(false);
  return (
    <>
      <p>会话到期时间从首次登录起固定，不因使用、轮询或刷新延长。</p>
      <Button
        onClick={() => {
          setSent(false);
          setSelected({ id: "all", current: true });
        }}
      >
        退出全部设备
      </Button>
      <DirectoryState query={query} />
      {query.data && (
        <DataTable label="本人设备会话">
          <thead>
            <tr>
              <th>设备</th>
              <th>来源</th>
              <th>最近活动</th>
              <th>固定截止</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            {query.data.items.map((item) => (
              <tr key={item.id}>
                <td>
                  {item.user_agent ?? "未知设备"}
                  {item.is_current && " · 当前设备"}
                </td>
                <td>{item.ip ?? "未记录"}</td>
                <td>{localTime(item.last_seen_at)}</td>
                <td>{localTime(item.expires_at)}</td>
                <td>
                  <Button
                    disabled={Boolean(item.revoked_at)}
                    onClick={() => {
                      setSent(false);
                      setSelected({ id: item.id, current: item.is_current });
                    }}
                  >
                    退出设备
                  </Button>
                </td>
              </tr>
            ))}
          </tbody>
        </DataTable>
      )}
      <DirectoryPagination query={query} />
      <ConfirmationDialog
        open={Boolean(selected)}
        contextKey={selected?.id ?? ""}
        title="退出设备会话"
        description="服务端撤销后，该设备需要重新登录。已受理运行继续按任务规则处理。"
        confirmLabel={sent ? "核验设备状态" : "确认退出"}
        onClose={() => setSelected(null)}
        onConfirm={async () => {
          if (!selected) return;
          if (!sent) {
            setSent(true);
            await authRequest(
              selected.id === "all"
                ? "/auth/logout-all"
                : `/auth/sessions/${selected.id}`,
              z.null(),
              undefined,
              selected.id === "all" ? "POST" : "DELETE",
            );
          }
          if (selected.current) {
            resetSession(true);
            api.expire();
          } else await query.reloadAsync();
        }}
      />
    </>
  );
}
