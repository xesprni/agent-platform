/** 七种模式的展示装配；执行、保存、门禁与唯一草稿继续由宿主协调。 */
import { lazy, Suspense } from "react";
import type {
  Change,
  CheckRequirements,
  JsonObject,
  PolicyBundle,
} from "../../api/contracts";
import { bundleSchema } from "../../api/contracts";
import { Button } from "../../components/ui";
import { BusinessIdField } from "../../components/BusinessIdField";
import { ChangeHistory } from "./ChangeHistory";
import { ChangeChecks } from "./ChangeChecks";
import {
  ChangeDiffEvidence,
  SimulationEvidence,
  type ChangeDiff,
} from "./ChangeEvidence";
import { PolicyJsonEditor } from "./PolicyDraftInputs";
import { OutputMessageStructure } from "./outputs/OutputMessageStructure";
import { PolicyOutputsEditor } from "./outputs/PolicyOutputsEditor";
import { PolicyFallbackEditor } from "./fallback/PolicyFallbackEditor";
const PolicyCanvas = lazy(() => import("./PolicyCanvas"));
interface ChangeEditorModeProps {
  mode: string;
  change: Change;
  requirements?: CheckRequirements;
  bundle: PolicyBundle;
  saveValidationError?: string;
  editable: boolean;
  busy: boolean;
  dirty: boolean;
  checkable: boolean;
  canSimulate: boolean;
  updateBundle: (bundle: PolicyBundle) => void;
  inputs: JsonObject;
  setInputs: (inputs: JsonObject) => void;
  businessId: string;
  setBusinessId: (value: string) => void;
  businessIdError?: string;
  simulationReport: unknown;
  onSimulate: () => void;
  diffReport: ChangeDiff | undefined;
  onDiff: () => void;
  reload: () => void | Promise<void>;
}
export function ChangeEditorMode({
  mode,
  change,
  requirements,
  bundle,
  saveValidationError,
  editable,
  busy,
  dirty,
  checkable,
  canSimulate,
  updateBundle,
  inputs,
  setInputs,
  businessId,
  setBusinessId,
  businessIdError,
  simulationReport,
  onSimulate,
  diffReport,
  onDiff,
  reload,
}: ChangeEditorModeProps) {
  return (
    <div className={`change-editor__mode change-editor__mode--${mode}`}>
      <Suspense fallback={<p>正在加载规则编辑器…</p>}>
        {mode === "graph" && (
          <PolicyCanvas
            changeId={change.id}
            policyId={change.policy_id}
            bundle={bundle}
            validationError={saveValidationError}
            onChange={updateBundle}
            disabled={!editable}
          />
        )}
      </Suspense>
      {mode === "bundle" && (
        <PolicyJsonEditor
          label={`完整策略包（schema_version=${bundle.schema_version}）`}
          value={bundle}
          disabled={!editable}
          onApply={(value) => updateBundle(bundleSchema.parse(value))}
        />
      )}
      {mode === "outputs" && (
        <div className="form-stack">
          <OutputMessageStructure bundle={bundle} />
          <h3>执行兜底</h3>
          <PolicyFallbackEditor
            bundle={bundle}
            disabled={!editable}
            onChange={updateBundle}
            validationError={saveValidationError}
          />
          <h3>投递目标</h3>
          <PolicyOutputsEditor
            bundle={bundle}
            disabled={!editable}
            onChange={updateBundle}
          />
        </div>
      )}
      {mode === "simulation" && (
        <div className="two-column">
          <div>
            <BusinessIdField
              value={businessId}
              onChange={setBusinessId}
              error={businessIdError}
              disabled={busy || !canSimulate}
            />
            <PolicyJsonEditor
              label="模拟输入（只执行已保存修订）"
              value={inputs}
              onApply={setInputs}
            />
            <Button
              variant="primary"
              disabled={dirty || busy || !canSimulate}
              onClick={onSimulate}
            >
              运行模拟
            </Button>
          </div>
          <SimulationEvidence value={simulationReport} />
        </div>
      )}
      {mode === "diff" && (
        <div>
          <Button disabled={busy} onClick={onDiff}>
            获取服务端差异
          </Button>
          <ChangeDiffEvidence value={diffReport} dirty={dirty} />
        </div>
      )}
      {mode === "history" && (
        <ChangeHistory
          key={`${change.id}:${change.revision}:${change.status}`}
          changeId={change.id}
          currentRevision={change.revision}
        />
      )}
      {mode === "checks" && (
        <ChangeChecks
          change={change}
          requirements={requirements}
          disabled={!checkable || dirty || busy}
          reload={reload}
        />
      )}
    </div>
  );
}
