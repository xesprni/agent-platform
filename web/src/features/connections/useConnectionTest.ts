/** 一次显式探测共用Toast反馈；卸载、隐藏和权限变化丢弃迟到结果。 */
import { useEffect, useRef, useState } from "react";
import { z } from "zod";
import { api, errorMessage } from "../../api/client";
import { policyConnectionConfigSchema } from "../../api/contracts";
import type { components } from "../../api/generated/openapi";
import { useToast } from "../../components/Toast";
import { useOverlayActivity } from "../../components/overlay/ModalSurface";
import { applicableConnectionConfig } from "./configuration";
import {
  credentialBody,
  type ConnectionConfig,
  type ConnectionKind,
  type CredentialDraft,
} from "./types";

interface ConnectionTestDraft {
  kind: ConnectionKind;
  config: ConnectionConfig;
  credential: CredentialDraft;
}
const probeResultSchema = z.object({
  status: z.literal("PASSED"),
  elapsed_ms: z.number().finite().nonnegative(),
});

/** body在动作开始时生成，使校验失败也由同一个错误Toast报告。 */
export function useConnectionTest({
  key,
  label,
  enabled,
}: {
  key: string;
  label: string;
  enabled: boolean;
}) {
  const toast = useToast();
  const visible = useOverlayActivity();
  const [pending, setPending] = useState(false);
  const controller = useRef<AbortController>();
  const available = useRef(false);
  const generation = useRef(0);
  useEffect(() => {
    available.current = enabled && visible;
    setPending(false);
    return () => {
      available.current = false;
      generation.current += 1;
      controller.current?.abort();
      controller.current = undefined;
    };
  }, [enabled, visible, key]);
  async function test(
    path: string,
    body?: () => components["schemas"]["TestConnectionDraftCommand"],
  ) {
    if (!available.current || controller.current) return;
    const request = new AbortController();
    controller.current = request;
    const current = generation.current;
    setPending(true);
    toast.dismiss(key);
    try {
      await api.request(path, probeResultSchema, {
        method: "POST",
        signal: request.signal,
        body: body?.(),
      });
      if (available.current && current === generation.current)
        toast.notify({ key, message: `${label}测试成功`, variant: "success" });
    } catch (cause) {
      if (
        available.current &&
        current === generation.current &&
        !request.signal.aborted
      )
        toast.notify({
          key,
          message: `${label}测试失败：${errorMessage(cause)}`,
          variant: "error",
        });
    } finally {
      if (controller.current === request) controller.current = undefined;
      if (available.current && current === generation.current)
        setPending(false);
    }
  }
  return { pending, test };
}

export function connectionDraftTestBody(
  draft: ConnectionTestDraft,
): components["schemas"]["TestConnectionDraftCommand"] {
  const config = policyConnectionConfigSchema.parse(
    applicableConnectionConfig(draft.kind, draft.config),
  );
  // 无认证HTTP保持空headers，不能将空token转换成Bearer凭据。
  const credential =
    draft.kind === "http" && !draft.credential.token
      ? {}
      : credentialBody(draft.kind, draft.credential);
  return { kind: draft.kind, config, credential };
}
