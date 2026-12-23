/** 会话采用新配置必须明确确认；已有运行和人工中断继续使用原固定快照。 */
import { usePagination } from "../../hooks/usePagination";
import { useCallback, useEffect, useRef, useState } from "react";
import { z } from "zod";
import { api } from "../../api/client";
import { listSchema } from "../../api/contracts";
import type { components } from "../../api/generated/openapi";
import {
  ConfirmationDialog,
  Field,
  Loading,
  Pagination,
  Button,
  Input,
  Select,
} from "../../components/ui";
import { FormDialog } from "../../components/overlay/FormDialog";
import { reloadConfirmedState, useRequest } from "../../hooks/useRequest";

const versionsSchema = listSchema(
  z.object({
    revision: z.number(),
    published: z.boolean(),
    dependency_notice: z.string().nullable().optional(),
  }),
);
interface ThreadProfileRevisionProps {
  threadId: string;
  profileId: string;
  current: number | null;
  busy: boolean;
  canExecute: boolean;
  onAdopt: () => Promise<void>;
  onDirtyChange?: (dirty: boolean) => void;
}

export function ThreadProfileRevision({
  threadId,
  profileId,
  current,
  busy,
  canExecute,
  onAdopt,
  onDirtyChange,
}: ThreadProfileRevisionProps) {
  const [open, setOpen] = useState(false);
  const [selection, setSelection] = useState<Version>();
  const target = selection?.revision ?? 0;
  const [reason, setReason] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [committed, setCommitted] = useState(false);
  const submitted = useRef(false);
  const sessionGeneration = useRef(0);
  const dirtyCallback = useRef(onDirtyChange);
  dirtyCallback.current = onDirtyChange;
  const dirty = open && !submitted.current && (!!selection || !!reason);
  useEffect(() => {
    dirtyCallback.current?.(dirty);
  }, [dirty]);
  useEffect(
    () => () => {
      dirtyCallback.current?.(false);
    },
    [],
  );
  const selected = selection;
  return (
    <>
      <Button
        type="button"
        onClick={() => {
          setSelection(undefined);
          setReason("");
          sessionGeneration.current += 1;
          submitted.current = false;
          setCommitted(false);
          setOpen(true);
        }}
      >
        会话配置：{current ? `固定 r${current}` : "待显式绑定"}
      </Button>
      <FormDialog
        open={open}
        title="会话采用配置"
        description="历史运行保留原快照，下一轮才采用明确选择的修订。"
        contextKey={`${threadId}:${current}:${busy}:${canExecute}`}
        onClose={() => {
          sessionGeneration.current += 1;
          setOpen(false);
        }}
        dirty={dirty}
        footer={<span />}
      >
        <p className="muted">
          新发布配置不会自动改变此会话。选择曾发布版本后，下一轮才采用；当前运行须先结束并确认停写。可分页查找所有曾发布修订。
        </p>
        {open && (
          <PublishedVersions
            profileId={profileId}
            selected={selected}
            committed={committed}
            setSelection={setSelection}
          />
        )}
        {selected?.dependency_notice && (
          <p role="status">{selected.dependency_notice}</p>
        )}
        <Field label="采用原因">
          <Input
            value={reason}
            disabled={committed}
            minLength={5}
            maxLength={2000}
            onChange={(event) => setReason(event.target.value)}
          />
        </Field>
        <Button
          disabled={
            !canExecute ||
            (!committed && busy) ||
            !selected ||
            Boolean(selected.dependency_notice) ||
            target === current ||
            reason.trim().length < 5
          }
          onClick={() => {
            if (!committed) submitted.current = false;
            setConfirming(true);
          }}
        >
          {committed ? "重新读取会话配置" : "采用所选配置"}
        </Button>
        <ConfirmationDialog
          open={confirming}
          contextKey={`${threadId}:${current}:${target}:${reason}:${busy}:${canExecute}`}
          title="采用会话配置版本"
          confirmLabel="确认采用"
          description={`将此会话从 ${current ? `r${current}` : "未绑定"} 切换至 r${target}。历史运行保留原快照，变更原因会记录到审计。`}
          onClose={() => setConfirming(false)}
          onConfirm={async () => {
            const generation = sessionGeneration.current;
            if (
              !canExecute ||
              (!submitted.current &&
                (busy || !selected || selected.dependency_notice))
            )
              throw new Error("当前会话不能切换，请刷新后重试。");
            if (!submitted.current) {
              await api.request(
                `/agent-threads/${threadId}/profile-revision`,
                z.unknown(),
                {
                  method: "POST",
                  body: {
                    expected_profile_revision: current,
                    revision: target,
                    reason,
                  } satisfies components["schemas"]["AdoptProfileRevisionCommand"],
                },
              );
              submitted.current = true;
              setCommitted(true);
            }
            await reloadConfirmedState(onAdopt);
            if (sessionGeneration.current !== generation) return;
            // 权威修订变化会重挂载浮层会话；显式结束已成功任务，避免重开确认。
            setConfirming(false);
            setOpen(false);
          }}
        />
      </FormDialog>
    </>
  );
}

type Version = z.infer<typeof versionsSchema>["items"][number];

/** 采用对话框负责选择与提交，只有打开时才读取分页的已发布目录。 */
function PublishedVersions({
  profileId,
  selected,
  committed,
  setSelection,
}: {
  profileId: string;
  selected?: Version;
  committed: boolean;
  setSelection: (value?: Version) => void;
}) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const versions = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/agents/${profileId}/versions?published=true&offset=${page * pageSize}&limit=${pageSize}`,
          versionsSchema,
          {
            signal,
          },
        ),
      [profileId, page, pageSize],
    ),
  );
  const options = versions.data?.items.filter((item) => item.published);
  const target = selected?.revision ?? 0;
  return (
    <>
      <Loading {...versions} retry={versions.reload} />
      <Field label="采用已发布修订">
        <Select
          value={target}
          disabled={committed}
          onChange={(event) =>
            setSelection(
              options?.find(
                (item) => item.revision === Number(event.target.value),
              ),
            )
          }
        >
          <option value={0}>请选择版本</option>
          {selected && !options?.some((item) => item.revision === target) && (
            <option value={target}>r{target}（已选择）</option>
          )}
          {options?.map((item) => (
            <option key={item.revision} value={item.revision}>
              r{item.revision}
              {item.dependency_notice ? "（需检查）" : ""}
            </option>
          ))}
        </Select>
      </Field>
      {versions.data && (
        <Pagination
          pageSize={pageSize}
          onPageSizeChange={setPageSize}
          page={page}
          total={versions.data.total}
          onChange={setPage}
        />
      )}
    </>
  );
}
