/** 草稿本地修改与权威 revision 分离；未保存内容不能送审或模拟，状态刷新后重新挂载编辑器。 */
import { useEffect, useMemo, useRef, useState } from "react";
import { RejectReview } from "./RejectReview";
import type { ChangeDiff } from "./ChangeEvidence";
import { ChangeEditorMode } from "./ChangeEditorMode";
import { ChangeStates, currentCheckPassed } from "./checks";
import { businessIdError } from "../../api/businessIdentity";
import { ApiError } from "../../api/client";
import {
  type Change,
  type CheckRequirements,
  type JsonObject,
} from "../../api/contracts";
import {
  Button,
  ConfirmationDialog,
  MetadataList,
  Feedback,
  Status,
  Tooltip,
  useToast,
} from "../../components/ui";
import { reloadConfirmedState, useMutation } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { policyApi } from "./api";
import { OverlayActivityScope } from "../../components/overlay/ModalSurface";
import {
  PolicyDraftInputs,
  PolicyDraftInputScope,
  usePolicyDraftInputs,
} from "./PolicyDraftInputs";
type ChangeEditorProps = {
  change: Change;
  rolloutActive?: boolean;
  initialMode?: "outputs";
  requirements?: CheckRequirements;
  refreshing?: boolean;
  reload: () => void | Promise<void>;
  onDirtyChange?: (dirty: boolean) => void;
  /** 同一实例分别保留编排和证据模式，跨工作视图不丢弃未应用输入。 */
  workspaceView?: "orchestration" | "validation";
  /** 含隐藏时的顶层视图；POP 切走时作废尚未确认的组内切换。 */
  workspaceNavigationKey?: string;
};
export function ChangeEditor(props: ChangeEditorProps) {
  return (
    <PolicyDraftInputs
      navigationKey={props.workspaceNavigationKey ?? props.workspaceView}
    >
      <ChangeEditorContent {...props} />
    </PolicyDraftInputs>
  );
}
function ChangeEditorContent({
  change,
  rolloutActive = false,
  reload,
  requirements,
  onDirtyChange,
  refreshing = false,
  workspaceView,
  initialMode,
}: ChangeEditorProps) {
  const auth = useAuth();
  const mutation = useMutation();
  const toast = useToast();
  const localInputs = usePolicyDraftInputs();
  const [resetEpoch, setResetEpoch] = useState(0);
  const [saved, setSaved] = useState(false);
  const [saveValidationError, setSaveValidationError] = useState("");
  const saveAttempt = useRef(false);
  const [confirmation, setConfirmation] = useState<{
    action: "approve" | "publish" | "submit-review";
    key: string;
  } | null>(null);
  const submission = useRef({ completed: false });
  const openConfirmation = (
    action: "approve" | "publish" | "submit-review",
  ) => {
    submission.current = { completed: false };
    setConfirmation({ action, key: crypto.randomUUID() });
  };
  const [bundle, setBundle] = useState(change.bundle);
  const [discardOpen, setDiscardOpen] = useState(false);
  const [tab, setTab] = useState(initialMode ?? "graph");
  const [evidenceTab, setEvidenceTab] = useState("checks");
  const [validationVisited, setValidationVisited] = useState(
    workspaceView === "validation",
  );
  const [orchestrationVisited, setOrchestrationVisited] = useState(
    workspaceView !== "validation",
  );
  useEffect(() => {
    if (workspaceView === "validation") setValidationVisited(true);
    if (workspaceView === "orchestration") setOrchestrationVisited(true);
  }, [workspaceView]);
  const activeTab = workspaceView === "validation" ? evidenceTab : tab;
  const selectTab = (next: string) => {
    if (workspaceView === "validation") setEvidenceTab(next);
    else setTab(next);
  };
  const [inputs, setInputs] = useState<JsonObject>({});
  const [businessId, setBusinessId] = useState("");
  const [simulationAttempted, setSimulationAttempted] = useState(false);
  const [simulationReport, setSimulationReport] = useState<unknown>();
  const [diffReport, setDiffReport] = useState<ChangeDiff>();
  const baseline = useMemo(
    () => JSON.stringify(change.bundle),
    [change.bundle],
  );
  const bundleDirty = useMemo(
    () => JSON.stringify(bundle) !== baseline,
    [bundle, baseline],
  );
  // 已应用的预览样例只需离开保护；仅未应用输入阻止保存和执行门禁。
  const dirty = bundleDirty || localInputs.blocking;
  const guardDirty =
    (!saved && dirty) ||
    localInputs.dirty ||
    Object.keys(inputs).length > 0 ||
    Boolean(businessId);
  useEffect(() => {
    onDirtyChange?.(guardDirty);
  }, [guardDirty, onDirtyChange]);
  const busy = mutation.pending || refreshing;
  const editable =
    auth.can("edit") &&
    change.status !== ChangeStates.published &&
    !busy &&
    !saved;
  // 编辑器可能在切换只读后交付末次事件，统一入口再次检查锁定状态。
  const updateBundle = (next: typeof bundle) => {
    if (editable) {
      setBundle(next);
      setSaveValidationError("");
    }
  };
  const checkable = auth.can("edit") && change.status === ChangeStates.draft;
  const gatePassed = currentCheckPassed(change);
  const confirmAction = async () => {
    const attempt = submission.current;
    if (!confirmation || dirty || !gatePassed)
      throw new Error("候选已变化，请刷新并重新确认。");
    if (!attempt.completed && confirmation.action === "publish") {
      if (
        rolloutActive ||
        !auth.can("publish") ||
        change.status !== ChangeStates.approved
      )
        throw new Error("当前候选不可发布。");
      await policyApi.action(change.id, "publish", {
        idempotency_key: confirmation.key,
      });
    } else if (!attempt.completed && confirmation.action === "submit-review") {
      if (!auth.can("edit") || change.status !== ChangeStates.draft)
        throw new Error("当前候选不可送审。");
      await policyApi.action(change.id, "submit-review", {
        expected_revision: change.revision,
      });
    } else if (!attempt.completed) {
      if (!auth.can("review") || change.status !== ChangeStates.inReview)
        throw new Error("当前候选不可批准。");
      await policyApi.action(change.id, "approve", {
        expected_revision: change.revision,
      });
    }
    attempt.completed = true;
    await reloadConfirmedState(reload);
  };
  const renderMode = (mode: string) => (
    <ChangeEditorMode
      key={resetEpoch}
      mode={mode}
      change={change}
      requirements={requirements}
      bundle={bundle}
      saveValidationError={saveValidationError}
      editable={editable}
      busy={busy}
      dirty={dirty}
      checkable={checkable}
      canSimulate={
        auth.can("execute") &&
        auth.can("data.read") &&
        change.status !== ChangeStates.published
      }
      updateBundle={updateBundle}
      inputs={inputs}
      setInputs={setInputs}
      businessId={businessId}
      setBusinessId={setBusinessId}
      businessIdError={
        simulationAttempted ? businessIdError(businessId) : undefined
      }
      simulationReport={simulationReport}
      onSimulate={() => {
        setSimulationAttempted(true);
        if (businessIdError(businessId)) return;
        void mutation.run(async () => {
          setSimulationReport(
            await policyApi.action(change.id, "simulate", {
              expected_revision: change.revision,
              business_id: businessId,
              inputs,
            }),
          );
        }, "模拟已完成，结果来自服务端。");
      }}
      diffReport={diffReport}
      onDiff={() =>
        void mutation.run(
          async () => setDiffReport(await policyApi.diff(change.id)),
          "差异已刷新。",
        )
      }
      reload={reload}
    />
  );
  const modeTabs = (
    <nav className="tabs change-editor__tabs" aria-label="流程编辑模式">
      {[
        ["graph", "流程画布"],
        ["outputs", "结果输出"],
        ["simulation", "模拟与 trace"],
        ["diff", "变更差异"],
        ["checks", "检查门禁"],
        ["history", "审核记录"],
        ["bundle", "完整配置"],
      ]
        .filter(
          ([id]) =>
            !workspaceView ||
            (workspaceView === "orchestration"
              ? ["graph", "outputs", "bundle"].includes(id)
              : ["simulation", "diff", "checks", "history"].includes(id)),
        )
        .map(([id, label]) => (
          <Button
            key={id}
            aria-current={activeTab === id ? "page" : undefined}
            onClick={() => {
              if (activeTab !== id)
                localInputs.protect(() => selectTab(id), workspaceView);
            }}
          >
            {label}
          </Button>
        ))}
    </nav>
  );
  return (
    <div className="change-editor">
      <ConfirmationDialog
        open={discardOpen}
        contextKey={`${change.id}:${change.revision}`}
        title="放弃本地修改"
        description="尚未保存的修改将被清除，恢复为当前已加载的草稿。"
        confirmLabel="确认放弃"
        tone="danger"
        onClose={() => setDiscardOpen(false)}
        onConfirm={async () => {
          setBundle(change.bundle);
          setResetEpoch((value) => value + 1);
        }}
      />
      <ConfirmationDialog
        open={confirmation !== null}
        contextKey={`${change.id}:${change.revision}:${change.status}:${dirty}:${gatePassed}:${auth.can("review")}:${auth.can("publish")}`}
        title={
          confirmation?.action === "approve"
            ? "批准当前候选"
            : confirmation?.action === "submit-review"
              ? "提交当前候选审核"
              : "发布策略版本"
        }
        description={
          confirmation?.action === "submit-review"
            ? "当前修订已通过检查；送审将固定候选与修订，等待人工审核。"
            : confirmation?.action === "approve"
              ? "以当前人工身份批准，服务端将固定此次修订的内容摘要。"
              : "确认后将全量使用此版本。按比例放量可使用策略页的「流量灰度」。"
        }
        confirmLabel={
          confirmation?.action === "approve"
            ? "确认批准"
            : confirmation?.action === "submit-review"
              ? "确认提交审核"
              : "确认发布"
        }
        onClose={() => setConfirmation(null)}
        onConfirm={confirmAction}
      >
        <MetadataList
          items={[
            { label: "候选", value: change.id },
            { label: "修订", value: change.revision },
            { label: "基线版本", value: change.base_version ?? "无" },
            {
              label: "检查状态",
              value: gatePassed ? "当前修订通过" : "未通过或过期",
            },
          ]}
        />
      </ConfirmationDialog>
      <div className="change-editor__actions">
        {workspaceView === "orchestration" ? (
          modeTabs
        ) : (
          <div className="change-editor__facts">
            {!workspaceView && <Status value={change.status} />}
            <span>
              {!workspaceView && `修订 ${change.revision} · `}
              基线 {change.base_version ?? "无"} · 来源{" "}
              {change.origin ?? "未记录"}
            </span>
            {change.status !== ChangeStates.published && (
              <Tooltip
                content={
                  gatePassed
                    ? "当前修订已通过服务端检查；审核与发布仍由服务端核验。"
                    : "当前检查报告缺失、未通过或已过期，请在“验证与记录”的“检查门禁”中完成服务端校验。"
                }
              >
                <span
                  tabIndex={0}
                  className={
                    gatePassed
                      ? "change-editor__gate--passed"
                      : "change-editor__gate"
                  }
                >
                  {gatePassed ? "当前修订检查通过" : "检查未通过或过期"}
                </span>
              </Tooltip>
            )}
            {dirty && !saved && <span className="dirty">尚未保存</span>}
          </div>
        )}
        <div className="actions change-editor__buttons">
          {dirty && !saved && (
            <Button disabled={busy} onClick={() => setDiscardOpen(true)}>
              放弃本地修改
            </Button>
          )}
          <Button
            disabled={
              busy ||
              localInputs.blocking ||
              (!saved && (!editable || !bundleDirty))
            }
            onClick={() =>
              void mutation.run(async () => {
                if (!saveAttempt.current) {
                  setSaveValidationError("");
                  try {
                    await policyApi.save(change.id, change.revision, bundle);
                  } catch (error) {
                    if (
                      bundle.fallback &&
                      error instanceof ApiError &&
                      (error.status === 422 ||
                        error.code === "INVALID_FALLBACK")
                    )
                      setSaveValidationError(error.message);
                    throw error;
                  }
                  saveAttempt.current = true;
                  setSaved(true);
                }
                await reloadConfirmedState(reload);
                toast.notify("草稿已保存");
              })
            }
          >
            {saved ? "重新读取草稿" : "保存草稿"}
          </Button>
          {(!workspaceView || workspaceView === "validation") && (
            <Button
              disabled={!checkable || dirty || busy}
              onClick={() => {
                if (workspaceView) {
                  localInputs.protect(() => {
                    setEvidenceTab("checks");
                    setValidationVisited(true);
                  }, "validation");
                } else localInputs.protect(() => setTab("checks"));
              }}
            >
              校验
            </Button>
          )}
          {(!workspaceView || change.status === ChangeStates.draft) && (
            <Button
              disabled={!checkable || !gatePassed || dirty || busy}
              onClick={() => openConfirmation("submit-review")}
            >
              提交审核
            </Button>
          )}
          {(!workspaceView || change.status === ChangeStates.inReview) && (
            <Button
              disabled={
                !auth.can("review") ||
                change.status !== ChangeStates.inReview ||
                !gatePassed ||
                dirty ||
                busy
              }
              onClick={() => openConfirmation("approve")}
            >
              人工批准
            </Button>
          )}
          {(!workspaceView || change.status === ChangeStates.approved) && (
            <Button
              variant="primary"
              disabled={
                !auth.can("publish") ||
                rolloutActive ||
                change.status !== ChangeStates.approved ||
                !gatePassed ||
                dirty ||
                busy
              }
              onClick={() => openConfirmation("publish")}
            >
              发布
            </Button>
          )}
        </div>
      </div>
      <Feedback error={mutation.error} notice={mutation.notice} />
      {saved && (
        <p role="status">草稿已保存；读取失败时再次保存只会重新读取。</p>
      )}
      {workspaceView !== "orchestration" && localInputs.blocking && (
        <p className="muted">
          存在未应用输入，请先应用或恢复，再保存、模拟或审核。
        </p>
      )}
      {busy && <p role="status">正在处理当前修订，编辑暂时锁定。</p>}
      {change.status === ChangeStates.published && (
        <p className="muted">
          此候选已发布，作为历史版本只读保留。新增门禁要求适用于下一候选；如需修改，请创建新草稿。历史运行可在运行证据页回放。
        </p>
      )}
      {editable && change.status !== ChangeStates.draft && (
        <p className="muted">
          修改后保存会产生新修订并作废本次检查与批准；需重新校验和送审。
        </p>
      )}
      {workspaceView !== "orchestration" && modeTabs}
      <div className="change-editor__body">
        {workspaceView ? (
          <>
            {(orchestrationVisited || workspaceView === "orchestration") && (
              <div
                hidden={workspaceView !== "orchestration"}
                className={`change-editor__view change-editor__view--${tab}`}
              >
                <OverlayActivityScope
                  active={workspaceView === "orchestration"}
                >
                  <PolicyDraftInputScope scope="orchestration">
                    {renderMode(tab)}
                  </PolicyDraftInputScope>
                </OverlayActivityScope>
              </div>
            )}
            {(validationVisited || workspaceView === "validation") && (
              <div
                hidden={workspaceView !== "validation"}
                className="change-editor__view"
              >
                <OverlayActivityScope active={workspaceView === "validation"}>
                  <PolicyDraftInputScope scope="validation">
                    {renderMode(evidenceTab)}
                  </PolicyDraftInputScope>
                </OverlayActivityScope>
              </div>
            )}
          </>
        ) : (
          renderMode(tab)
        )}
      </div>
      {(!workspaceView || change.status === ChangeStates.inReview) && (
        <RejectReview
          change={change}
          disabled={
            !auth.can("review") ||
            change.status !== ChangeStates.inReview ||
            dirty ||
            busy
          }
          reload={reload}
        />
      )}
    </div>
  );
}
