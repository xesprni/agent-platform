/** 日志按服务端事实分页；不根据当前流程状态生成虚假历史。 */
import { useCallback } from "react";
import { DataTable, Loading, Pagination } from "../../components/ui";
import { FormDialog } from "../../components/overlay/FormDialog";
import { usePagination } from "../../hooks/usePagination";
import { useRequest } from "../../hooks/useRequest";
import { workflowManagementApi } from "./workflowManagementApi";
const labels: Record<string, string> = {
  "policy.create": "创建流程",
  "policy.publish": "发布流程",
  "policy.business_domain.update": "设置业务域",
  "policy.pause": "暂停流程",
  "policy.resume": "恢复发布",
  "policy.rollback": "回退版本",
  "policy.delete": "删除流程",
  "change.create": "创建草稿",
  "change.save": "保存草稿",
  "change.check": "检查流程",
  "change.submit_review": "提交审核",
  "change.approve": "审核通过",
  "change.reject": "审核退回",
};
export function WorkflowOperationsDialog({
  id,
  name,
  onClose,
}: {
  id: string;
  name: string;
  onClose: () => void;
}) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        workflowManagementApi.operations(id, page, pageSize, signal),
      [id, page, pageSize],
    ),
  );
  return (
    <FormDialog
      open
      title="操作日志"
      description={name}
      onClose={onClose}
      cancelLabel="关闭"
    >
      <Loading
        {...query}
        retry={query.reload}
        empty={query.data?.total === 0}
      />
      {query.data && (
        <>
          <DataTable label="流程操作日志">
            <thead>
              <tr>
                <th>操作</th>
                <th>操作人</th>
                <th>结果</th>
                <th>操作时间</th>
              </tr>
            </thead>
            <tbody>
              {query.data.items.map((item) => (
                <tr key={item.id}>
                  <td>{labels[item.action] ?? item.action}</td>
                  <td>{item.actor ?? "历史账号"}</td>
                  <td>
                    {item.outcome === "success"
                      ? "成功"
                      : item.outcome === "rejected"
                        ? "已拒绝"
                        : "失败"}
                  </td>
                  <td>{new Date(item.created_at).toLocaleString("zh-CN")}</td>
                </tr>
              ))}
            </tbody>
          </DataTable>
          <Pagination
            page={page}
            pageSize={pageSize}
            onPageSizeChange={setPageSize}
            total={query.data.total}
            onChange={setPage}
          />
        </>
      )}
    </FormDialog>
  );
}
