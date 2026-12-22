/** 检查报告留在结果区，样例运行与证据补充在有候选上下文的辅助层完成。 */
import { OverlayPresence } from "../../components/overlay/OverlayPresence";
import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { z } from "zod";
import { type Change, type CheckRequirements } from "../../api/contracts";
import {
  Disclosure,
  DataTable,
  Button,
  Input,
  Feedback,
  Field,
  JsonEditor,
  JsonView,
  MetadataList,
  Status,
} from "../../components/ui";
import { Drawer } from "../../components/overlay/Drawer";
import { reloadConfirmedState, useMutation } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { usePolicyInput } from "./PolicyDraftInputs";
import { policyApi } from "./api";
import { checkReportSchema } from "./checks";
import { businessIdSchema } from "../../api/businessIdentity";
import { BusinessIdValue } from "../../components/BusinessIdField";
interface Props {
  change: Change;
  requirements?: CheckRequirements;
  disabled: boolean;
  reload: () => void | Promise<void>;
}
export function ChangeChecks(props: Props) {
  const { change, requirements, disabled } = props;
  const [open, setOpen] = useState(false);
  const parsed = checkReportSchema.safeParse(change.check_report);
  return (
    <section>
      <h3>发布检查门禁</h3>
      <p className="muted">
        校验固定当前修订、内容摘要和策略要求。必需项未通过时不能送审；历史覆盖报告不得把旧结论作为真实标签。
      </p>
      {requirements && (
        <div className="toolbar">
          <Status
            value={
              requirements.fixed_samples_required
                ? "固定样例：必需"
                : "固定样例：选做"
            }
          />
          <Status
            value={
              requirements.historical_replay_required
                ? "历史回放：必需"
                : "历史回放：选做"
            }
          />
          <span>
            历史最少 {requirements.minimum_replay_samples} 条，覆盖率 ≥{" "}
            {Math.round(requirements.minimum_replay_coverage * 100)}%
          </span>
        </div>
      )}
      {parsed.success ? (
        <DataTable label="发布检查门禁">
          <thead>
            <tr>
              <th>检查项</th>
              <th>要求</th>
              <th>服务端状态</th>
            </tr>
          </thead>
          <tbody>
            {parsed.data.checks.map((check) => (
              <tr key={check.name}>
                <td>{check.name}</td>
                <td>{check.required ? "必需" : "选做"}</td>
                <td>
                  <Status value={check.status} />
                </td>
              </tr>
            ))}
          </tbody>
        </DataTable>
      ) : (
        <p className="muted">当前修订尚无完整检查报告。</p>
      )}
      <Button disabled={disabled} onClick={() => setOpen(true)}>
        补充 / 校验证据
      </Button>
      <OverlayPresence>
        {open && (
          <CheckEvidenceForm {...props} onClose={() => setOpen(false)} />
        )}
      </OverlayPresence>
      <Disclosure title="服务端完整报告">
        <JsonView value={change.check_report} />
      </Disclosure>
    </section>
  );
}
function CheckEvidenceForm({
  change,
  requirements,
  disabled,
  reload,
  onClose,
}: Props & { onClose: () => void }) {
  const { can } = useAuth();
  const parsed = checkReportSchema.safeParse(change.check_report);
  const initialSamples = parsed.success
    ? parsed.data.evidence.fixed_sample_runs
    : {};
  const initialReplays = parsed.success
    ? parsed.data.evidence.replay_run_ids.join(",")
    : "";
  const [samples, setSamples] =
    useState<Record<string, string>>(initialSamples);
  const [replays, setReplays] = useState(initialReplays);
  const [rawDirty, setRawDirty] = useState(false);
  const [result, setResult] = useState<z.infer<typeof simulationSchema>>();
  const [submitted, setSubmitted] = useState(false);
  const completed = useRef(false);
  const mutation = useMutation();
  const dirty =
    !submitted &&
    (rawDirty ||
      JSON.stringify(samples) !== JSON.stringify(initialSamples) ||
      replays !== initialReplays);
  usePolicyInput(dirty, false);
  const locked = disabled || mutation.pending || submitted;
  return (
    <Drawer
      open
      title="补充与校验证据"
      size="large"
      contextKey={`${change.id}:${change.revision}`}
      onClose={onClose}
      dirty={dirty}
      pending={mutation.pending}
      description="关联真实模拟与回放运行；服务端核对修订、内容、输入及期望结果。"
      footer={
        <Button
          variant="primary"
          disabled={mutation.pending || disabled || (!submitted && rawDirty)}
          onClick={() =>
            void mutation.run(async () => {
              if (!completed.current) {
                await policyApi.action(change.id, "check", {
                  expected_revision: change.revision,
                  fixed_sample_runs: samples,
                  replay_run_ids: replays
                    .split(",")
                    .map((value) => value.trim())
                    .filter(Boolean),
                });
                completed.current = true;
                setSubmitted(true);
              }
              await reloadConfirmedState(reload);
              onClose();
            })
          }
        >
          {submitted ? "重新读取检查结果" : "执行完整门禁校验"}
        </Button>
      }
    >
      <MetadataList
        items={[
          { label: "候选", value: change.id },
          { label: "修订", value: change.revision },
          { label: "基线", value: change.base_version ?? "无" },
        ]}
      />
      {requirements?.fixed_samples.map((sample) => {
        const identity = businessIdSchema.safeParse(sample.inputs.business_id);
        return (
          <Disclosure
            title={`固定样例 ${sample.id}${samples[sample.id] ? ` · 已关联 ${samples[sample.id]}` : ""}`}
            key={sample.id}
          >
            <MetadataList
              items={[
                {
                  label: "固定业务 ID",
                  value: (
                    <BusinessIdValue
                      value={identity.success ? identity.data : null}
                    />
                  ),
                },
              ]}
            />
            {!identity.success && (
              <p role="status">
                此固定样例缺少有效业务 ID，请先更新样例定义再运行。
              </p>
            )}
            <div className="two-column">
              <JsonView value={sample.inputs} />
              <JsonView value={sample.expected_result} />
            </div>
            <Button
              disabled={
                locked ||
                !can("execute") ||
                !can("data.read") ||
                !identity.success
              }
              onClick={() => {
                if (!identity.success) return;
                void mutation.run(async () => {
                  const receipt = simulationSchema.parse(
                    await policyApi.action(change.id, "simulate", {
                      expected_revision: change.revision,
                      business_id: identity.data,
                      inputs: sample.inputs,
                    }),
                  );
                  setSamples((previous) => ({
                    ...previous,
                    [sample.id]: receipt.run_id,
                  }));
                  setResult(receipt);
                }, "样例模拟已返回，请执行门禁校验核对期望结果。");
              }}
            >
              运行此固定样例
            </Button>
          </Disclosure>
        );
      })}
      <JsonEditor
        label="固定样例证据（sample_id → simulation_run_id）"
        value={samples}
        disabled={locked}
        onDirtyChange={setRawDirty}
        onApply={(value) => {
          const next = z.record(z.string(), z.string()).safeParse(value);
          if (!next.success) {
            throw new Error(
              "证据须为 sample_id 到 simulation_run_id 字符串的映射。",
            );
          }
          setSamples(next.data);
        }}
      />
      <Field
        label="历史回放 run_id（逗号分隔）"
        hint="在运行证据详情使用当前候选进行快照回放，再填写新回放 run_id。"
      >
        <Input
          disabled={locked}
          value={replays}
          onChange={(event) => setReplays(event.target.value)}
        />
      </Field>
      {result && (
        <>
          <p>
            <Link to={`/runs/${result.run_id}`}>查看固定样例运行证据</Link>
          </p>
          <JsonView value={result} />
        </>
      )}
      {submitted && <p role="status">检查已提交，重试只重新读取结果。</p>}
      <Feedback error={mutation.error} notice={mutation.notice} />
    </Drawer>
  );
}
const simulationSchema = z.object({ run_id: z.string().min(1) }).passthrough();
