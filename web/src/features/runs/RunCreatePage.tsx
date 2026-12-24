import { DebugOnly } from "../../components/DebugMode";
import { RefreshCw } from "lucide-react";
/** 评估任务保留同次请求 ID；真实 RunResponse 经解析后定位实际运行。 */
import "./run-task.css";
import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { Link, useNavigate } from "react-router-dom";
import type { components } from "../../api/generated/openapi";
import { api } from "../../api/client";
import { runSchema, type JsonObject } from "../../api/contracts";
import { businessIdError } from "../../api/businessIdentity";
import { BusinessIdField } from "../../components/BusinessIdField";
import { TaskPage } from "../../components/TaskPage";
import {
  IconButton,
  Button,
  Input,
  Field,
  Feedback,
  JsonEditor,
  Panel,
  Tabs,
  Disclosure,
  useToast,
} from "../../components/ui";
import { UnsavedChangesGuard } from "../../components/overlay/UnsavedChangesGuard";
import { useReturnTo, withReturnTo } from "../../hooks/useListLocation";
import { reloadConfirmedState, useMutation } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";

export function RunCreatePage() {
  const auth = useAuth();
  const identity = `${auth.user?.tenant_id}:${auth.user?.id}:${auth.can("execute")}`;
  return <RunCreateTask key={identity} identity={identity} />;
}

function RunCreateTask({ identity }: { identity: string }) {
  const { can } = useAuth();
  const backTo = useReturnTo("/runs");
  const navigate = useNavigate();
  const mutation = useMutation();
  const toast = useToast();
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);
  const created = useRef<string>();
  const [submitted, setSubmitted] = useState(false);
  const [section, setSection] = useState("details");
  const [requestId, setRequestId] = useState<string>(() => crypto.randomUUID());
  const [eventTime, setEventTime] = useState(() => new Date().toISOString());
  const [scenario, setScenario] = useState("");
  const [businessId, setBusinessId] = useState("");
  const [businessAttempted, setBusinessAttempted] = useState(false);
  const [subject, setSubject] = useState("");
  const [data, setData] = useState<JsonObject>({});
  const [rawDirty, setRawDirty] = useState(false);
  const [requestChanged, setRequestChanged] = useState(false);
  const dirty =
    !submitted &&
    Boolean(
      scenario ||
        businessId ||
        subject ||
        rawDirty ||
        requestChanged ||
        Object.keys(data).length,
    );
  async function submit() {
    if (!can("execute")) return;
    setBusinessAttempted(true);
    if (!submitted && businessIdError(businessId)) {
      setSection("details");
      return;
    }
    await mutation.run(async () => {
      if (!created.current) {
        const result = await api.request("/evaluations", runSchema, {
          method: "POST",
          body: {
            request_id: requestId,
            business_id: businessId,
            scenario,
            subject_id: subject,
            event_time: eventTime,
            data,
          } satisfies components["schemas"]["EvaluationCommand"],
        });
        created.current = result.id;
        if (!live.current) return;
        flushSync(() => setSubmitted(true));
      }
      const id = created.current;
      if (!live.current || !id) return;
      await reloadConfirmedState(async () => {
        const run = await api.request(`/runs/${id}`, runSchema);
        if (run.id !== id) throw new Error("返回的运行身份不匹配。");
      });
      if (live.current) {
        toast.notify("评估已提交");
        navigate(withReturnTo(`/runs/${id}`, backTo), { replace: true });
      }
    });
  }
  return (
    <TaskPage
      layout="workspace"
      title="提交评估"
      navigation={
        <Tabs
          label="评估请求章节"
          value={section}
          items={[
            { value: "details", label: "请求参数" },
            { value: "content", label: "输入数据" },
          ]}
          onChange={setSection}
        />
      }
      backTo={backTo}
      description="提交评估后可查看结果。失败重试会保留原编号，避免重复执行。"
      footer={
        can("execute") && (
          <div className="task-form-actions">
            {submitted && (
              <p role="status">
                评估已提交。若读取失败，重试只会读取实际运行。
              </p>
            )}
            <Feedback error={mutation.error} />
            <div className="toolbar">
              <Link className="ui-button" to={backTo}>
                取消
              </Link>
              <Button
                type="submit"
                form="run-create-form"
                variant="primary"
                disabled={mutation.pending || (!submitted && rawDirty)}
              >
                {submitted ? "重新读取运行" : "提交评估"}
              </Button>
            </div>
            {rawDirty && !submitted && (
              <p className="muted">请先应用输入 JSON，或恢复原输入。</p>
            )}
          </div>
        )
      }
    >
      <UnsavedChangesGuard
        dirty={dirty}
        resourceKey={identity}
        resourceName="评估请求"
      />
      {!can("execute") ? (
        <p role="status">当前账号无执行权限，无法提交评估。</p>
      ) : (
        <Panel>
          <form
            id="run-create-form"
            onInvalidCapture={(event) => {
              setBusinessAttempted(true);
              const target = event.target;
              if (!(target instanceof HTMLElement)) return;
              const invalidSection = target.closest<HTMLElement>(
                "[data-task-section]",
              )?.dataset.taskSection;
              if (invalidSection && invalidSection !== section) {
                event.preventDefault();
                setSection(invalidSection);
                requestAnimationFrame(() => target.focus());
              }
            }}
            className="form-stack run-create-form"
            onSubmit={(event) => {
              event.preventDefault();
              void submit();
            }}
          >
            <fieldset disabled={mutation.pending || submitted}>
              <div hidden={section !== "details"} data-task-section="details">
                <div className="form-grid">
                  <Field
                    label="业务分类"
                    help="与目标已发布策略的业务分类一致。"
                  >
                    <Input
                      required
                      value={scenario}
                      onChange={(event) => setScenario(event.target.value)}
                    />
                  </Field>
                  <Field
                    label="业务主体编号"
                    help="被评估用户、账户或业务对象的标识。"
                  >
                    <Input
                      required
                      value={subject}
                      onChange={(event) => setSubject(event.target.value)}
                    />
                  </Field>
                  <BusinessIdField
                    value={businessId}
                    onChange={setBusinessId}
                    error={
                      businessAttempted
                        ? businessIdError(businessId)
                        : undefined
                    }
                  />
                </div>
                <DebugOnly>
                  <Disclosure
                    title="高级请求参数"
                    description="请求编号已自动生成，失败重试会保留同一编号。"
                  >
                    <Field
                      label="请求编号"
                      help="同一次评估使用相同编号防止重复执行；只有发起新评估才重新生成。"
                    >
                      <Input
                        required
                        value={requestId}
                        onChange={(event) => {
                          setRequestId(event.target.value);
                          setRequestChanged(true);
                        }}
                      />
                    </Field>
                    <div className="run-request-meta">
                      <p className="muted">事件时间：{eventTime}</p>
                      <IconButton
                        label="生成新请求 ID"
                        type="button"
                        onClick={() => {
                          setRequestId(crypto.randomUUID());
                          setEventTime(new Date().toISOString());
                          setRequestChanged(true);
                        }}
                      >
                        <RefreshCw size={16} aria-hidden="true" />
                      </IconButton>
                    </div>
                  </Disclosure>
                </DebugOnly>
              </div>
              <div hidden={section !== "content"} data-task-section="content">
                <JsonEditor
                  label="输入 data"
                  value={data}
                  onApply={setData}
                  onDirtyChange={setRawDirty}
                />
              </div>
            </fieldset>
          </form>
        </Panel>
      )}
    </TaskPage>
  );
}
