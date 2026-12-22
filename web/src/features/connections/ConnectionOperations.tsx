/** 连接辅助动作固定对象与修订；历史阅读、指标测试和凭据轮换互不混用。 */
import { OverlayPresence } from "../../components/overlay/OverlayPresence";
import {
  Button,
  ConfirmationDialog,
  JsonView,
  Loading,
} from "../../components/ui";
import { FormDialog } from "../../components/overlay/FormDialog";
import { useCallback, useEffect, useRef, useState } from "react";
import { Activity, FlaskConical, History, KeyRound } from "lucide-react";
import { z } from "zod";
import { ResourceDeleteAction } from "../resource-management/ResourceDeleteAction";
import { api } from "../../api/client";
import type { components } from "../../api/generated/openapi";
import { ActionMenu } from "../../components/ActionMenu";
import { Drawer } from "../../components/overlay/Drawer";

import { reloadConfirmedState, useRequest } from "../../hooks/useRequest";
import { useConnectionTest } from "./useConnectionTest";
import { ConnectionHistory } from "./ConnectionHistory";
import { CredentialFields } from "./CredentialFields";
import {
  ConnectionWriteUnknownError,
  confirmConnectionWrite,
} from "./writeOutcome";
import {
  ConnectionDefaults,
  connectionDetailSchema,
  credentialBody,
  type ConnectionDetail,
} from "./types";
type View = "metrics" | "history" | "rotate";
export function ConnectionOperations({
  connection,
  canManage,
  reload,
  onDirtyChange,
  onHistory,
  presentation = "menu",
}: {
  connection: ConnectionDetail;
  canManage: boolean;
  reload: () => Promise<void>;
  onDirtyChange?: (dirty: boolean) => void;
  onHistory?: () => void;
  presentation?: "menu" | "inline";
}) {
  const [view, setView] = useState<View>();
  const [rotationDirty, setRotationDirty] = useState(false);
  const [deleteDirty, setDeleteDirty] = useState(false);
  const immutable = !canManage || Boolean(connection.deleted_at);
  const probe = useConnectionTest({
    key: `connection-test:${connection.id}:${connection.revision}:${connection.credential_generation}`,
    label: `${connection.name}：连接`,
    enabled: !immutable && connection.enabled,
  });
  const dirty = !immutable && (rotationDirty || deleteDirty);
  const dirtyCallback = useRef(onDirtyChange);
  dirtyCallback.current = onDirtyChange;
  useEffect(() => {
    dirtyCallback.current?.(dirty);
  }, [dirty]);
  useEffect(
    () => () => {
      dirtyCallback.current?.(false);
    },
    [],
  );
  const open = (next: View) => {
    setView(next);
  };
  const path = `/connections/${encodeURIComponent(connection.id)}`;
  const receiptSchema = connectionDetailSchema.refine(
    (value) => value.id === connection.id,
    "连接写入回执与当前对象不一致",
  );
  return (
    <>
      <ActionMenu
        presentation={presentation}
        contextLabel={connection.name}
        items={[
          {
            id: "test",
            icon: <FlaskConical size={16} />,
            group: "inspect",
            label: probe.pending ? "正在测试…" : "测试连接",
            disabled: immutable || !connection.enabled || probe.pending,
            onSelect: () => probe.test(`${path}/test`),
          },
          {
            id: "metrics",
            icon: <Activity size={16} />,
            group: "inspect",
            label: "池指标",
            disabled: !canManage,
            onSelect: () => open("metrics"),
          },
          {
            id: "history",
            label: "历史修订",
            icon: <History size={16} />,
            group: "inspect",
            onSelect: () => (onHistory ? onHistory() : open("history")),
          },
          {
            id: "rotate",
            icon: <KeyRound size={16} />,
            group: "manage",
            label: "轮换凭据",
            disabled: immutable,
            onSelect: () => open("rotate"),
          },
        ]}
      />
      <Drawer
        open={view === "metrics" || view === "history"}
        title={`${connection.name} · ${view === "history" ? "历史修订" : "池指标"}`}
        size="large"
        contextKey={`${connection.id}:${connection.revision}:${view}`}
        onClose={() => setView(undefined)}
      >
        {view === "history" && (
          <ConnectionHistory
            connectionId={connection.id}
            current={connection.revision}
            selected={[]}
            onChange={() => undefined}
            disabled
            readOnly
          />
        )}
        {view === "metrics" && <ConnectionMetrics connection={connection} />}
      </Drawer>
      <OverlayPresence>
        {view === "rotate" && (
          <CredentialRotation
            connection={connection}
            reload={reload}
            onClose={() => setView(undefined)}
            onDirtyChange={setRotationDirty}
          />
        )}
      </OverlayPresence>
      <ResourceDeleteAction
        onDirtyChange={setDeleteDirty}
        kind="connection"
        label="连接"
        target={{ ...connection, version: `r${connection.revision}` }}
        allowed={canManage}
        remove={(reason) =>
          api.request(path, receiptSchema, {
            method: "DELETE",
            body: {
              expected_revision: connection.revision,
              reason,
            } satisfies components["schemas"]["DeleteConnectionCommand"],
          })
        }
        read={() => api.request(path, receiptSchema)}
        reload={reload}
      />
    </>
  );
}
function ConnectionMetrics({ connection }: { connection: ConnectionDetail }) {
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/connections/${encodeURIComponent(connection.id)}/metrics`,
          z.unknown(),
          { signal },
        ),
      [connection.id],
    ),
  );
  return (
    <>
      <p className="muted">
        {connection.name} · r{connection.revision} · 凭据代次{" "}
        {connection.credential_generation}
      </p>
      <Loading {...query} retry={query.reload} />
      {!query.loading && !query.error && query.data !== undefined && (
        <JsonView value={query.data} />
      )}
    </>
  );
}
function CredentialRotation({
  connection,
  reload,
  onClose,
  onDirtyChange,
}: {
  connection: ConnectionDetail;
  reload: () => Promise<void>;
  onClose: () => void;
  onDirtyChange?: (dirty: boolean) => void;
}) {
  const [credential, setCredential] = useState(ConnectionDefaults.credential);
  const [compatible, setCompatible] = useState([connection.revision]);
  const [confirming, setConfirming] = useState(false);
  const [pending, setPending] = useState(false);
  const [committed, setCommitted] = useState(false);
  const submitted = useRef(false);
  const [unknown, setUnknown] = useState(false);
  const active = useRef(false);
  const dirty =
    !committed &&
    (Boolean(credential.username || credential.password || credential.token) ||
      compatible.length !== 1 ||
      compatible[0] !== connection.revision);
  useEffect(() => {
    onDirtyChange?.(dirty || pending);
  }, [dirty, pending, onDirtyChange]);
  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
      onDirtyChange?.(false);
    };
  }, [onDirtyChange]);
  return (
    <FormDialog
      open
      title={`${connection.name} · 轮换凭据`}
      contextKey={`${connection.id}:${connection.revision}:${connection.credential_generation}`}
      dirty={dirty}
      pending={pending}
      onClose={onClose}
      description="秘密只单向提交；兼容修订必须逐一验证。取消后清除未提交秘密。"
      footer={
        <Button
          variant="primary"
          disabled={
            pending ||
            (!committed &&
              !(credential.username || credential.password || credential.token))
          }
          onClick={() => setConfirming(true)}
        >
          {unknown
            ? "核验轮换结果"
            : committed
              ? "重新读取轮换结果"
              : "验证并轮换凭据"}
        </Button>
      }
    >
      <CredentialFields
        value={credential}
        kind={connection.kind}
        onChange={setCredential}
        disabled={pending || committed || unknown}
      />
      <ConnectionHistory
        connectionId={connection.id}
        current={connection.revision}
        selected={compatible}
        onChange={setCompatible}
        disabled={pending || committed || unknown}
      />
      {committed && <p role="status">凭据已轮换；再次确认仅重新读取结果。</p>}
      <ConfirmationDialog
        open={confirming}
        contextKey={`${connection.id}:${connection.revision}:${connection.credential_generation}:${compatible.join(",")}`}
        title="验证并轮换凭据"
        confirmLabel={unknown ? "核验轮换结果" : "验证并轮换凭据"}
        description={`验证 ${compatible.map((value) => `r${value}`).join("、")}，其它修订不会自动获得新凭据。旧请求在排空期限内可完成。`}
        onClose={() => setConfirming(false)}
        onConfirm={async () => {
          setPending(true);
          try {
            if (unknown) {
              await reload();
              throw new Error(
                "已重新读取连接，请核对凭据代次和兼容范围；本次结果未知，不会再次轮换。",
              );
            }
            if (!submitted.current) {
              try {
                await confirmConnectionWrite(() =>
                  api.request(
                    `/connections/${encodeURIComponent(connection.id)}/rotate-credential`,
                    connectionDetailSchema.refine(
                      (value) => value.id === connection.id,
                      "连接轮换回执与当前对象不一致",
                    ),
                    {
                      method: "POST",
                      body: {
                        expected_generation: connection.credential_generation,
                        compatible_revisions: compatible,
                        credential: credentialBody(connection.kind, credential),
                      } satisfies components["schemas"]["RotateCredentialCommand"],
                    },
                  ),
                );
              } catch (cause) {
                if (
                  cause instanceof ConnectionWriteUnknownError &&
                  active.current
                )
                  setUnknown(true);
                throw cause;
              }
              submitted.current = true;
              if (!active.current) return;
              setCredential(ConnectionDefaults.credential);
              setCommitted(true);
            }
            await reloadConfirmedState(reload);
            if (active.current) onClose();
          } finally {
            if (active.current) setPending(false);
          }
        }}
      />
    </FormDialog>
  );
}
