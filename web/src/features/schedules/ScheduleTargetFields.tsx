/** 按目标类型组织计划输入；高级参数与可视化字段共享同一草稿。 */
import type { JsonObject } from "../../api/contracts";
import { BusinessIdField } from "../../components/BusinessIdField";
import { businessIdError } from "../../api/businessIdentity";
import {
  Disclosure,
  Field,
  JsonEditor,
  Input,
  Textarea,
} from "../../components/ui";
import { ScheduleResourcePicker } from "./ScheduleResourcePicker";
import { ScanTargetFields } from "./ScanTargetFields";
import {
  numberParameter,
  objectParameter,
  stringParameter,
} from "./parameterValues";
import { ScheduleDefaults } from "./constants";
import type { Schedule } from "./types";
export function ScheduleTargetFields({
  target,
  versionMode,
  value,
  onChange,
  onRawDirtyChange,
  showErrors = false,
}: {
  target: Schedule["target_kind"];
  versionMode: Schedule["version_mode"];
  value: JsonObject;
  onChange: (value: JsonObject) => void;
  onRawDirtyChange?: (source: string, dirty: boolean) => void;
  showErrors?: boolean;
}) {
  const update = (key: string, next: unknown) =>
    onChange({ ...value, [key]: next });
  const policyRequired = target === "RULE_EVALUATION" || target === "DATA_SCAN";
  return (
    <div className="form-stack">
      {(target === "RULE_EVALUATION" || target === "REPLAY") && (
        <BusinessIdField
          value={stringParameter(value.business_id)}
          required={target === "RULE_EVALUATION"}
          error={
            (showErrors && target === "RULE_EVALUATION") ||
            (typeof value.business_id === "string" && value.business_id)
              ? businessIdError(stringParameter(value.business_id))
              : undefined
          }
          onChange={(businessId) => update("business_id", businessId || null)}
          help={
            target === "REPLAY"
              ? "留空继承源运行业务 ID；源运行缺少编号时必须填写，仅关联新回放。"
              : "本计划新评估关联的订单或申请编号；每轮仍使用独立请求 ID。"
          }
        />
      )}
      {(policyRequired || target === "AGENT_ANALYSIS") && (
        <ScheduleResourcePicker
          resource="policies"
          label={policyRequired ? "关联 Workflow" : "关联策略（可选）"}
          required={policyRequired}
          value={stringParameter(value.policy_id)}
          onChange={(id) => update("policy_id", id || null)}
        />
      )}
      {policyRequired && versionMode === "fixed" && (
        <Field label="固定 Workflow 版本">
          <Input
            required
            type="number"
            min={1}
            value={
              typeof value.policy_version === "number"
                ? value.policy_version
                : ""
            }
            onChange={(event) =>
              update("policy_version", Number(event.target.value))
            }
          />
        </Field>
      )}
      {target === "AGENT_ANALYSIS" && (
        <>
          <ScheduleResourcePicker
            resource="agents"
            label="分析 Agent"
            required
            value={stringParameter(value.profile_id)}
            onChange={(id) => update("profile_id", id)}
          />
          {versionMode === "fixed" && (
            <Field label="固定 Agent 发布修订">
              <Input
                required
                type="number"
                min={1}
                value={
                  typeof value.profile_revision === "number"
                    ? value.profile_revision
                    : ""
                }
                onChange={(event) =>
                  update("profile_revision", Number(event.target.value))
                }
              />
            </Field>
          )}
          <Field label="分析任务说明">
            <Textarea
              rows={4}
              maxLength={ScheduleDefaults.maxContentLength}
              value={stringParameter(value.content)}
              placeholder="分析窗口内的历史结果，提出有证据的改进建议，形成待审核草稿。"
              onChange={(event) => update("content", event.target.value)}
            />
          </Field>
        </>
      )}
      {target === "REPLAY" && (
        <>
          <Field label="原运行编号">
            <Input
              required
              value={stringParameter(value.source_run_id)}
              onChange={(event) => update("source_run_id", event.target.value)}
            />
          </Field>
          <Field label="候选变更编号（留空复核原版本）">
            <Input
              value={stringParameter(value.candidate_change_id)}
              onChange={(event) =>
                update("candidate_change_id", event.target.value || null)
              }
            />
          </Field>
          <p className="muted">
            回放使用原运行固定的输入与特征，不重新读取当前外部数据。
          </p>
        </>
      )}
      <Field
        label="数据窗口（秒）"
        hint="以计划逻辑时刻为终点向前取窗口；延迟扫描不会改变窗口。"
      >
        <Input
          required
          type="number"
          min={1}
          max={ScheduleDefaults.maxWindowSeconds}
          value={numberParameter(
            value.window_seconds,
            ScheduleDefaults.windowSeconds,
          )}
          onChange={(event) =>
            update("window_seconds", Number(event.target.value))
          }
        />
      </Field>
      {target === "DATA_SCAN" && (
        <>
          <p className="muted">
            扫描来源的每条事件必须包含 business_id；编号缺失时该批不会推进游标。
          </p>
          <ScanTargetFields
            value={objectParameter(value.scan)}
            onChange={(scan) => update("scan", scan)}
            onRawDirtyChange={onRawDirtyChange}
          />
        </>
      )}
      {target === "AGENT_ANALYSIS" && (
        <p className="muted">
          提示词协议2 的 JSON
          模式将下方参数对象作为用户输入；文本模式不接受非空参数对象。调度窗口由服务端独立注入，不能通过参数覆盖。旧协议仍保留原窗口封装。
        </p>
      )}
      <Disclosure title="业务输入参数">
        <JsonEditor
          onDirtyChange={(dirty) => onRawDirtyChange?.("payload", dirty)}
          label="业务输入 JSON"
          value={objectParameter(value.payload)}
          onApply={(payload) => update("payload", payload)}
        />
      </Disclosure>
      <Disclosure title="高级目标参数">
        <JsonEditor
          onDirtyChange={(dirty) => onRawDirtyChange?.("parameters", dirty)}
          label="完整目标参数 JSON"
          value={value}
          onApply={onChange}
        />
      </Disclosure>
    </div>
  );
}
