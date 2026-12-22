/** 连接写入完成后保存真实 ID；刷新失败只重读，取消旧页面不能撤销服务端写入。 */
import { useEffect, useRef, useState } from "react";
import { api, errorMessage } from "../../api/client";
import { policyConnectionConfigSchema } from "../../api/contracts";
import type {
  CreateConnectionRequest,
  ReviseConnectionRequest,
} from "../../api/requests";
import { reloadConfirmedState } from "../../hooks/useRequest";
import {
  connectionDetailSchema,
  credentialBody,
  type ConnectionConfig,
  type ConnectionDetail,
  type ConnectionKind,
  type CredentialDraft,
} from "./types";
import { confirmConnectionWrite } from "./writeOutcome";
import { useToast } from "../../components/Toast";
import { applicableConnectionConfig } from "./configuration";
interface ConnectionSaveDraft {
  name: string;
  kind: ConnectionKind;
  config: ConnectionConfig;
  credential: CredentialDraft;
}
export function useConnectionSave(connection?: ConnectionDetail) {
  const toast = useToast();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [submitted, setSubmitted] = useState(false);
  const [completed, setCompleted] = useState<string>();
  const committed = useRef<string>();
  const busy = useRef(false);
  const active = useRef(false);
  const controller = useRef<AbortController>();
  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
      controller.current?.abort();
    };
  }, []);
  async function save(draft: ConnectionSaveDraft) {
    if (!active.current || busy.current) return;
    busy.current = true;
    setPending(true);
    setError("");
    try {
      if (!committed.current) {
        const config = policyConnectionConfigSchema.parse(
          applicableConnectionConfig(draft.kind, draft.config),
        );
        // 切换类型保留其他协议的秘密草稿，但只能提交当前协议实际使用的凭据。
        const hasCredential =
          draft.kind === "http"
            ? Boolean(draft.credential.token)
            : Boolean(draft.credential.username || draft.credential.password);
        // 编辑时不发送空凭据，避免把“保持原凭据”误解释为替换成空账号。
        const credential = hasCredential
          ? { credential: credentialBody(draft.kind, draft.credential) }
          : {};
        const saved = await confirmConnectionWrite(() =>
          api.request(
            connection
              ? `/connections/${encodeURIComponent(connection.id)}/revisions`
              : "/connections",
            connectionDetailSchema.refine(
              (value) => !connection || value.id === connection.id,
              "连接写入回执与当前对象不一致",
            ),
            {
              method: "POST",
              body: connection
                ? ({
                    expected_revision: connection.revision,
                    config,
                    ...credential,
                  } satisfies ReviseConnectionRequest)
                : ({
                    name: draft.name,
                    kind: draft.kind,
                    config,
                    ...credential,
                  } satisfies CreateConnectionRequest),
            },
          ),
        );
        committed.current = saved.id;
        if (!active.current) return;
        setSubmitted(true);
      }
      const id = committed.current;
      controller.current = new AbortController();
      await reloadConfirmedState(async () => {
        await api.request(
          `/connections/${encodeURIComponent(id)}`,
          connectionDetailSchema.refine(
            (value) => value.id === id,
            "连接响应与当前对象不一致",
          ),
          { signal: controller.current?.signal },
        );
      });
      if (active.current) {
        toast.notify(connection ? "连接配置已保存" : "连接已登记");
        setCompleted(id);
      }
    } catch (cause) {
      if (active.current) setError(errorMessage(cause));
    } finally {
      busy.current = false;
      if (active.current) setPending(false);
    }
  }
  return { pending, error, submitted, completed, save };
}
