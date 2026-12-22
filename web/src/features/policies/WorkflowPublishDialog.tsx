/** 只发布已审核的精确候选；失败重试沿用幂等键，写入成功后只重读。 */
import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  Button,
  Feedback,
  Field,
  Loading,
  Pagination,
  Select,
} from "../../components/ui";
import { FormDialog } from "../../components/overlay/FormDialog";
import { usePagination } from "../../hooks/usePagination";
import {
  reloadConfirmedState,
  useMutation,
  useRequest,
} from "../../hooks/useRequest";
import { workflowManagementApi } from "./workflowManagementApi";
import { policyApi } from "./api";
export function WorkflowPublishDialog({
  id,
  name,
  reload,
  onClose,
}: {
  id: string;
  name: string;
  reload: () => Promise<void>;
  onClose: () => void;
}) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        workflowManagementApi.approved(id, page, pageSize, signal),
      [id, page, pageSize],
    ),
  );
  const [candidate, setCandidate] = useState("");
  const [submitted, setSubmitted] = useState(false);
  const key = useRef(crypto.randomUUID());
  const committed = useRef(false);
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);
  const mutation = useMutation();
  return (
    <FormDialog
      open
      title="发布流程"
      description={`${name}：仅可发布已通过检查及人工审核的流程版本。`}
      onClose={onClose}
      pending={mutation.pending}
      dirty={Boolean(candidate)}
      footer={
        <Button
          type="submit"
          form="workflow-publish"
          variant="primary"
          disabled={!candidate || mutation.pending}
        >
          {submitted ? "重试发布" : "确认发布"}
        </Button>
      }
    >
      <form
        id="workflow-publish"
        className="form-stack"
        onSubmit={(event) => {
          event.preventDefault();
          setSubmitted(true);
          void mutation.run(async () => {
            if (!committed.current) {
              await policyApi.action(candidate, "publish", {
                idempotency_key: key.current,
              });
              committed.current = true;
            }
            await reloadConfirmedState(reload);
            if (live.current) onClose();
          });
        }}
      >
        <Loading {...query} retry={query.reload} />
        {query.data?.total === 0 && (
          <p role="status">
            暂无已审核的流程版本，请先完成编排、检查与审核。
            <Link to={`/policies/${encodeURIComponent(id)}?view=orchestration`}>
              前往编排和审核
            </Link>
          </p>
        )}
        <Field label="已审核版本">
          <Select
            required
            value={candidate}
            disabled={submitted || mutation.pending}
            onChange={(event) => setCandidate(event.target.value)}
          >
            <option value="">请选择已审核草稿</option>
            {candidate &&
              !query.data?.items.some((item) => item.id === candidate) && (
                <option value={candidate}>已选草稿</option>
              )}
            {query.data?.items.map((item) => (
              <option key={item.id} value={item.id}>
                {item.id.slice(0, 8)} · r{item.revision}
              </option>
            ))}
          </Select>
        </Field>
        {query.data && (
          <Pagination
            page={page}
            pageSize={pageSize}
            onPageSizeChange={setPageSize}
            total={query.data.total}
            onChange={setPage}
          />
        )}
        <Feedback error={mutation.error} />
      </form>
    </FormDialog>
  );
}
