/** 策略版本与回滚辅助层；同次创建/回滚成功后的重试只读取权威状态。 */
import { OverlayPresence } from "../../components/overlay/OverlayPresence";
import { useEffect, useRef, useState } from "react";
import { Undo2 } from "lucide-react";
import type { Change } from "../../api/contracts";
import {
  Button,
  ChoiceRow,
  Input,
  ConfirmationDialog,
  Field,
  Feedback,
  MetadataList,
  JsonDetails,
  Tabs,
} from "../../components/ui";
import { Drawer } from "../../components/overlay/Drawer";
import { FormDialog } from "../../components/overlay/FormDialog";
import { ActionMenu } from "../../components/ActionMenu";
import { reloadConfirmedState, useMutation } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { applicationMysqlOutput, isLegacyMysqlOutput } from "./outputs/draft";
import { emptyBundle, policyApi } from "./api";
import { PolicyVersionHistory } from "./PolicyVersionHistory";
import { PolicyActivityHistory } from "./PolicyActivityHistory";
import { PolicyRolloutControl } from "./rollout/PolicyRolloutControl";
interface Props {
  policy: {
    id: string;
    name: string;
    scenario: string;
    active_version: number | null;
    rollout_active?: boolean;
  };
  change?: Change;
  dirty: boolean;
  refreshing: boolean;
  reload: () => Promise<void>;
  onCreated: (id: string) => void;
  onDirtyChange: (dirty: boolean) => void;
}
export function PolicyOperations(props: Props) {
  const { can } = useAuth();
  const [creating, setCreating] = useState(false);
  const [correctMysql, setCorrectMysql] = useState(false);
  const [createPending, setCreatePending] = useState(false);
  const legacyOutputs = (props.change?.bundle.outputs ?? []).filter(
    isLegacyMysqlOutput,
  );
  const [history, setHistory] = useState(false);
  const [historyView, setHistoryView] = useState("versions");
  const [activityVisited, setActivityVisited] = useState(false);
  const [rollback, setRollback] = useState(false);
  const created = useRef<string>();
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);
  return (
    <>
      {can("edit") && (
        <Button
          disabled={props.dirty || props.refreshing}
          onClick={() => {
            created.current = undefined;
            setCorrectMysql(false);
            setCreating(true);
          }}
        >
          创建新草稿
        </Button>
      )}
      <Button onClick={() => setHistory(true)}>版本与记录</Button>
      <PolicyRolloutControl {...props} />
      <ActionMenu
        items={[
          {
            id: "rollback",
            label: "回滚",
            icon: <Undo2 size={16} />,
            group: "danger",
            description: "按固定目标版本回滚新请求",
            danger: true,
            disabled:
              !can("publish") ||
              props.dirty ||
              props.refreshing ||
              Boolean(props.policy.rollout_active) ||
              props.policy.active_version == null,
            onSelect: () => setRollback(true),
          },
        ]}
      />
      <ConfirmationDialog
        open={creating}
        contextKey={`${props.policy.id}:${props.change?.id}:${props.change?.revision}:${props.policy.active_version}:${can("edit")}:${props.dirty}`}
        title="创建新草稿"
        description="复制所示已保存候选，基于当前生效版本创建独立草稿，不修改现有候选。"
        confirmLabel="确认创建草稿"
        onClose={() => setCreating(false)}
        onConfirm={async () => {
          if (!can("edit") || props.dirty)
            throw new Error("当前不可创建草稿。");
          if (!created.current) {
            if (legacyOutputs.length && !correctMysql)
              throw new Error(
                "来源含历史 MySQL 外部连接引用，请明确选择将新草稿的这些输出改为应用库后再创建。",
              );
            const source = props.change?.bundle ?? emptyBundle();
            const bundle =
              correctMysql && legacyOutputs.length
                ? {
                    ...source,
                    outputs: source.outputs?.map(applicationMysqlOutput),
                  }
                : source;
            setCreatePending(true);
            try {
              const result = await policyApi.createChange(
                props.policy.id,
                bundle,
                props.policy.active_version,
              );
              created.current = result.id;
            } finally {
              if (live.current) setCreatePending(false);
            }
          }
          if (!live.current) return;
          await reloadConfirmedState(props.reload);
          if (live.current && created.current) props.onCreated(created.current);
        }}
      >
        {legacyOutputs.length > 0 && (
          <section aria-label="新草稿的历史 MySQL 输出纠正">
            <p>
              以下输出保留旧外部连接引用。当前 MySQL
              输出使用应用数据库；仅在新草稿中移除列出的连接引用，保留其他字段、预算及连接快照。已发布版本保持原样。
            </p>
            <MetadataList
              items={legacyOutputs.map((output) => ({
                label: output.id,
                value: output.connection_ref,
              }))}
            />
            <ChoiceRow
              label="将新草稿的历史 MySQL 输出改为应用库"
              checked={correctMysql}
              disabled={createPending || Boolean(created.current)}
              onChange={(event) => setCorrectMysql(event.target.checked)}
            />
          </section>
        )}
        <MetadataList
          items={[
            { label: "策略", value: props.policy.name },
            {
              label: "来源候选",
              value: props.change
                ? `${props.change.id} · r${props.change.revision}`
                : "空策略包",
            },
            { label: "基线版本", value: props.policy.active_version ?? "无" },
          ]}
        />
      </ConfirmationDialog>
      <Drawer
        open={history}
        title="版本与记录"
        size="large"
        onClose={() => setHistory(false)}
        description={`${props.policy.name} · 当前生效版本 ${props.policy.active_version ?? "未发布"}`}
      >
        {history && (
          <>
            <Tabs
              label="策略历史类别"
              value={historyView}
              items={[
                { value: "versions", label: "发布版本" },
                { value: "activity", label: "发布与回滚记录" },
              ]}
              onChange={(next) => {
                setHistoryView(next);
                if (next === "activity") setActivityVisited(true);
              }}
            />
            <div hidden={historyView !== "versions"}>
              <PolicyVersionHistory
                key={`${props.policy.id}:${props.policy.active_version}`}
                policyId={props.policy.id}
                activeVersion={props.policy.active_version}
              />
            </div>
            {(activityVisited || historyView === "activity") && (
              <div hidden={historyView !== "activity"}>
                <PolicyActivityHistory policyId={props.policy.id} />
              </div>
            )}
            <JsonDetails
              title="策略技术信息"
              value={{ id: props.policy.id, scenario: props.policy.scenario }}
            />
          </>
        )}
      </Drawer>
      {can("publish") && (
        <OverlayPresence>
          {rollback && (
            <PolicyRollback {...props} onClose={() => setRollback(false)} />
          )}
        </OverlayPresence>
      )}
    </>
  );
}
function PolicyRollback({
  policy,
  reload,
  onClose,
  onDirtyChange,
}: Props & { onClose: () => void }) {
  const [target, setTarget] = useState(1);
  const [reason, setReason] = useState("");
  const [submitted, setSubmitted] = useState(false);
  const attempt = useRef({ completed: false, key: crypto.randomUUID() });
  const live = useRef(true);
  const mutation = useMutation();
  const dirty = !submitted && Boolean(reason || target !== 1);
  useEffect(() => {
    onDirtyChange(dirty);
  }, [dirty, onDirtyChange]);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
      onDirtyChange(false);
    };
  }, [onDirtyChange]);
  return (
    <FormDialog
      open
      title="回滚策略版本"
      contextKey={`${policy.id}:${policy.active_version}`}
      dirty={dirty}
      pending={mutation.pending}
      onClose={onClose}
      description="新请求将恢复使用目标版本；当前版本和历史运行证据继续保留。"
      footer={
        <Button
          disabled={
            mutation.pending ||
            (!submitted &&
              (!reason.trim() || target < 1 || !Number.isInteger(target)))
          }
          onClick={() =>
            void mutation.run(async () => {
              if (policy.active_version == null)
                throw new Error("当前策略不可回滚。");
              if (!attempt.current.completed) {
                await policyApi.rollback(policy.id, {
                  target_version: target,
                  expected_version: policy.active_version,
                  reason,
                  idempotency_key: attempt.current.key,
                });
                attempt.current.completed = true;
                if (live.current) setSubmitted(true);
              }
              if (!live.current) return;
              await reloadConfirmedState(reload);
              if (live.current) onClose();
            })
          }
        >
          {submitted ? "重新读取状态" : "确认回滚"}
        </Button>
      }
    >
      <MetadataList
        items={[
          { label: "策略", value: policy.name },
          { label: "当前版本", value: policy.active_version ?? "未发布" },
        ]}
      />
      <fieldset disabled={mutation.pending || submitted}>
        <Field label="目标版本">
          <Input
            type="number"
            min={1}
            required
            value={target}
            onChange={(event) => setTarget(Number(event.target.value))}
          />
        </Field>
        <Field label="回滚原因">
          <Input
            required
            maxLength={2000}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
        </Field>
      </fieldset>
      {submitted && <p role="status">回滚已提交，重试只读取权威状态。</p>}
      <Feedback error={mutation.error} />
    </FormDialog>
  );
}
