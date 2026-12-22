/** 新会话使用稳定幂等键；失败后的重试沿用同一选择和标题，防止重复创建。 */
import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";
import {
  Button,
  Feedback,
  Field,
  Input,
  Loading,
  Pagination,
  Select,
} from "../../components/ui";
import { FormDialog } from "../../components/overlay/FormDialog";
import { usePagination } from "../../hooks/usePagination";
import { useMutation, useRequest } from "../../hooks/useRequest";
import { withReturnTo } from "../../hooks/useListLocation";
import { useAuth } from "../auth/AuthProvider";
import { agentSummarySchema, threadSchema } from "./types";
import { AgentNavigation } from "./agentNavigation";
import { chatThreadPath } from "./chatPaths";

export function NewChatDialog({
  source,
  onClose,
}: {
  source: string;
  onClose: () => void;
}) {
  const { can, user } = useAuth();
  const navigate = useNavigate();
  const mutation = useMutation();
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  const [profileId, setProfileId] = useState("");
  const [title, setTitle] = useState("");
  const [submitted, setSubmitted] = useState(false);
  const key = useRef(crypto.randomUUID());
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/agents?offset=${page * pageSize}&limit=${pageSize}`,
          listSchema(agentSummarySchema),
          { signal },
        ),
      [page, pageSize],
    ),
  );
  const locked = mutation.pending || submitted;
  return (
    <FormDialog
      open
      title="新建聊天"
      description="选择一个已发布并启用的 Agent，创建独立聊天会话。"
      onClose={onClose}
      pending={mutation.pending}
      dirty={Boolean(profileId || title)}
      contextKey={`${user?.tenant_id}:${user?.id}`}
      footer={
        <Button
          type="submit"
          form="new-chat-form"
          variant="primary"
          disabled={mutation.pending || !profileId || !can("execute")}
        >
          {submitted ? "重试进入聊天" : "开始聊天"}
        </Button>
      }
    >
      <form
        id="new-chat-form"
        className="form-stack"
        onSubmit={(event) => {
          event.preventDefault();
          if (!can("execute")) return;
          setSubmitted(true);
          void mutation.run(async () => {
            const thread = await api.request("/agent-threads", threadSchema, {
              method: "POST",
              body: {
                profile_id: profileId,
                title: title.trim() || "新聊天",
                idempotency_key: key.current,
              },
            });
            if (!mounted.current) return;
            navigate(
              withReturnTo(
                chatThreadPath(thread.profile_id, thread.id),
                source,
              ),
            );
          });
        }}
      >
        <Field label="聊天标题（可选）">
          <Input
            disabled={locked}
            maxLength={120}
            value={title}
            placeholder="例如：分析今日订单"
            onChange={(event) => setTitle(event.target.value)}
          />
        </Field>
        <Loading {...query} retry={query.reload} />
        <Field label="选择 Agent">
          <Select
            disabled={locked}
            required
            value={profileId}
            onChange={(event) => setProfileId(event.target.value)}
          >
            <option value="">选择用于聊天的 Agent</option>
            {profileId &&
              !query.data?.items.some((item) => item.id === profileId) && (
                <option value={profileId}>已选择的 Agent</option>
              )}
            {query.data?.items.map((agent) => (
              <option
                key={agent.id}
                value={agent.id}
                disabled={!AgentNavigation.canConverse(agent, can("execute"))}
              >
                {agent.name}
                {agent.active_revision
                  ? ` · r${agent.active_revision}`
                  : " · 未发布"}
                {!agent.enabled ? " · 已停用" : ""}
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
        <Feedback placement="inline" error={mutation.error} />
      </form>
    </FormDialog>
  );
}
