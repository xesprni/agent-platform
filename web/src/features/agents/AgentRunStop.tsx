/** 停止真实运行，收到取消回执后仍等待服务端写入者退出；离页不触发此动作。 */
import { useEffect, useRef, useState } from "react";
import { Square } from "lucide-react";
import { agentRunSchema } from "./types";
import { api } from "../../api/client";
import { Button, Feedback } from "../../components/ui";
import { useMutation } from "../../hooks/useRequest";

interface AgentRunStopProps {
  runId: string;
  cancellable: boolean;
  stopping: boolean;
  onRequested: () => void;
}

/** 由父组件按会话/运行身份挂载；重复取消只使用原运行的幂等取消入口。 */
export function AgentRunStop({
  runId,
  cancellable,
  stopping,
  onRequested,
}: AgentRunStopProps) {
  const mutation = useMutation();
  const [accepted, setAccepted] = useState(false);
  const mounted = useRef(true);
  const latest = useRef({ runId, onRequested });
  latest.current = { runId, onRequested };
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  return (
    <>
      <Button
        type="button"
        variant="danger"
        disabled={!cancellable || stopping || mutation.pending || accepted}
        onClick={() => {
          if (!cancellable || stopping || mutation.pending || accepted) return;
          const requestedId = runId;
          void mutation.run(async () => {
            await api.request(
              `/agent-runs/${encodeURIComponent(requestedId)}/cancel`,
              agentRunSchema.refine(
                (run) => run.id === requestedId,
                "停止回执与当前运行不一致",
              ),
              { method: "POST" },
            );
            if (mounted.current && latest.current.runId === requestedId) {
              setAccepted(true);
              latest.current.onRequested();
            }
          });
        }}
      >
        <Square size={14} aria-hidden="true" />
        {mutation.pending || stopping || accepted ? "停止中…" : "停止"}
      </Button>
      <Feedback error={mutation.error} />
    </>
  );
}
