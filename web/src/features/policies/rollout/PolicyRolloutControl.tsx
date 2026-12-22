/** 策略页的灰度入口，打开后才读取该轮两组运行的实际数量。 */
import { useCallback, useState } from "react";
import { RefreshCw } from "lucide-react";
import type { Change } from "../../../api/contracts";
import {
  Button,
  DataTable,
  Drawer,
  IconButton,
  Loading,
} from "../../../components/ui";
import { useRequest } from "../../../hooks/useRequest";
import { useAuth } from "../../auth/AuthProvider";
import { ChangeStates, currentCheckPassed } from "../checks";
import { RolloutShares } from "../../../api/policyTraffic";
import { rolloutApi, type RolloutOverview } from "./api";
import { RolloutForm, rolloutLabels, type RolloutEdit } from "./RolloutForm";
import "./rollout.css";

interface Props {
  policy: {
    id: string;
    name: string;
    active_version: number | null;
    rollout_active?: boolean;
  };
  change?: Change;
  dirty: boolean;
  refreshing: boolean;
  reload: () => Promise<void>;
  onDirtyChange: (dirty: boolean) => void;
}

export function PolicyRolloutControl(props: Props) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button onClick={() => setOpen(true)}>
        {props.policy.rollout_active ? "灰度进行中" : "流量灰度"}
      </Button>
      {open && (
        <RolloutPanel
          key={`${props.policy.id}:${props.change?.id}:${props.change?.revision}`}
          {...props}
          close={() => setOpen(false)}
        />
      )}
    </>
  );
}

function RolloutPanel({
  policy,
  change,
  dirty,
  refreshing,
  reload,
  onDirtyChange,
  close,
}: Props & { close: () => void }) {
  const { can } = useAuth();
  const current = useRequest(
    useCallback((signal) => rolloutApi.read(policy.id, signal), [policy.id]),
  );
  const [edit, setEdit] = useState<RolloutEdit | null>(null);
  const state = current.data;
  const active = state?.action === "start" || state?.action === "adjust";
  const ready = !dirty && !refreshing && !current.loading && !current.error;
  const approved =
    change?.status === ChangeStates.approved &&
    currentCheckPassed(change) &&
    change.base_version === policy.active_version &&
    policy.active_version !== null;
  const start = () => {
    if (approved && change && policy.active_version !== null)
      setEdit({
        action: "start",
        changeId: change.id,
        revision: change.revision,
        stable: policy.active_version,
      });
  };
  return (
    <>
      <Drawer
        open
        title="流量灰度"
        size="medium"
        description={policy.name}
        onClose={close}
      >
        <Loading {...current} retry={current.reload} />
        {!current.loading && !current.error && (
          <>
            {state ? (
              <RolloutGroups state={state} />
            ) : (
              <p>此策略尚无灰度记录。</p>
            )}
            {!active && !approved && can("publish") && (
              <p className="muted">
                {policy.active_version === null
                  ? "首次发布需先建立稳定版本。"
                  : "选择基于当前稳定版本且已人工批准的候选后，可以开始灰度。"}
              </p>
            )}
            <div className="actions">
              {can("publish") &&
                (active && state
                  ? (["adjust", "stop", "promote"] as const).map((action) => (
                      <Button
                        key={action}
                        variant={action === "adjust" ? "primary" : "secondary"}
                        disabled={!ready}
                        onClick={() => setEdit({ action, rollout: state })}
                      >
                        {rolloutLabels[action]}
                      </Button>
                    ))
                  : approved && (
                      <Button
                        variant="primary"
                        disabled={!ready}
                        onClick={start}
                      >
                        开始灰度
                      </Button>
                    ))}
              <IconButton label="刷新统计" onClick={current.reload}>
                <RefreshCw size={16} aria-hidden />
              </IconButton>
            </div>
          </>
        )}
      </Drawer>
      {edit && can("publish") && (
        <RolloutForm
          policyId={policy.id}
          edit={edit}
          onDirtyChange={onDirtyChange}
          close={() => setEdit(null)}
          reload={async () => {
            await current.reloadAsync();
            await reload();
          }}
        />
      )}
    </>
  );
}

function RolloutGroups({ state }: { state: RolloutOverview }) {
  const finished = state.action === "stop" || state.action === "promote";
  const groups = [
    {
      name: `稳定版 v${state.stable_version}`,
      bps: RolloutShares.total - state.basis_points,
      counts: state.stable,
    },
    {
      name: `灰度版 v${state.candidate_version}`,
      bps: state.basis_points,
      counts: state.candidate,
    },
  ];
  const status =
    state.action === "stop"
      ? "已停止"
      : state.action === "promote"
        ? "已全量发布"
        : "进行中";
  return (
    <>
      <h3>
        v{state.candidate_version} 灰度 · {status}
      </h3>
      <DataTable label="本轮灰度运行统计" className="policy-rollout-counts">
        <thead>
          <tr>
            <th>版本</th>
            <th>{finished ? "结束时比例" : "分配比例"}</th>
            <th>已受理</th>
            <th>失败</th>
            <th>超时</th>
          </tr>
        </thead>
        <tbody>
          {groups.map(({ name, bps, counts }) => (
            <tr key={name}>
              <th scope="row">{name}</th>
              <td>{RolloutShares.percent(bps)}%</td>
              <td>{counts.accepted}</td>
              <td>{counts.failed}</td>
              <td>{counts.timed_out}</td>
            </tr>
          ))}
        </tbody>
      </DataTable>
      <p className="muted">
        按主体 ID
        分桶。数量统计本轮首次受理的线上运行，重复请求和执行重试只计一次。
      </p>
    </>
  );
}
