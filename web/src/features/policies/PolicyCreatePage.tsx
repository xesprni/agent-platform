/** 策略与固定检查要求一次创建；已提交后的失败只重读，防止重复产生策略。 */
import "./policy-task.css";
import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { Link, useNavigate } from "react-router-dom";
import { TaskPage } from "../../components/TaskPage";
import {
  Button,
  Input,
  Field,
  Feedback,
  Panel,
  Tabs,
  useToast,
} from "../../components/ui";
import { UnsavedChangesGuard } from "../../components/overlay/UnsavedChangesGuard";
import { useReturnTo, withReturnTo } from "../../hooks/useListLocation";
import { useMutation, reloadConfirmedState } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { WorkflowDomainField, type WorkflowDomain } from "./WorkflowDomainField";
import { policyApi } from "./api";
import {
  CheckRequirementsForm,
  defaultCheckRequirements,
} from "./CheckRequirementsForm";

export function PolicyCreatePage() {
  const auth = useAuth();
  const identity = `${auth.user?.tenant_id}:${auth.user?.id}:${auth.can("edit")}`;
  return <PolicyCreateTask key={identity} identity={identity} />;
}

function PolicyCreateTask({ identity }: { identity: string }) {
  const auth = useAuth();
  const backTo = useReturnTo("/policies");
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
  const [name, setName] = useState("");
  const [businessDomain,setBusinessDomain]=useState<WorkflowDomain|"">("");
  const [description, setDescription] = useState("");
  const [requirements, setRequirements] = useState(defaultCheckRequirements);
  const [rawDirty, setRawDirty] = useState(false);
  const dirty =
    !submitted &&
    Boolean(
      name ||
        businessDomain ||
        description ||
        rawDirty ||
        JSON.stringify(requirements) !==
          JSON.stringify(defaultCheckRequirements()),
    );
  const locked = mutation.pending || submitted;
  async function submit() {
    if (!auth.can("edit")) return;
    await mutation.run(async () => {
      if (!created.current) {
        if(!businessDomain) throw new Error("请选择归属业务。");
        const result = await policyApi.create({
          name,
          business_domain:businessDomain,
          description,
          check_requirements: requirements,
        });
        created.current = result.id;
        if (!live.current) return;
        flushSync(() => setSubmitted(true));
      }
      const id = created.current;
      if (!live.current || !id) return;
      await reloadConfirmedState(async () => {
        const result = await policyApi.detail(id);
        if (result.id !== id) throw new Error("返回的策略身份不匹配。");
      });
      if (live.current) {
        toast.notify("Workflow 已创建");
        navigate(withReturnTo(`/policies/${id}`, backTo), { replace: true });
      }
    });
  }
  return (
    <TaskPage
      layout="workspace"
      title="新建 Workflow"
      navigation={
        <Tabs
          label="Workflow 创建章节"
          value={section}
          items={[
            { value: "details", label: "基本信息" },
            { value: "content", label: "发布检查" },
          ]}
          onChange={setSection}
        />
      }
      backTo={backTo}
      description="流程信息与发布检查要求将同时保存；检查要求创建后固定。"
      footer={
        auth.can("edit") && (
          <div className="task-form-actions">
            {submitted && (
              <p role="status">
                Workflow 已创建。若读取失败，重试只会读取已创建的策略。
              </p>
            )}
            <Feedback error={mutation.error} />
            <div className="toolbar">
              <Link className="ui-button" to={backTo}>
                取消
              </Link>
              <Button
                type="submit"
                form="policy-create-form"
                variant="primary"
                disabled={mutation.pending || (!submitted && rawDirty)}
              >
                {submitted ? "重新读取策略" : "创建 Workflow"}
              </Button>
            </div>
            {rawDirty && !submitted && (
              <p className="muted">请先应用固定样例 JSON，或恢复原输入。</p>
            )}
          </div>
        )
      }
    >
      <UnsavedChangesGuard
        dirty={dirty}
        resourceKey={identity}
        resourceName="新策略"
      />
      {!auth.can("edit") ? (
        <p role="status">当前账号无策略编辑权限，无法创建 Workflow。</p>
      ) : (
        <Panel>
          <form
            id="policy-create-form"
            onInvalidCapture={(event) => {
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
            className="form-stack policy-create-form"
            onSubmit={(event) => {
              event.preventDefault();
              void submit();
            }}
          >
            <fieldset disabled={locked}>
              <div hidden={section !== "details"} data-task-section="details">
                <div className="form-grid">
                  <Field label="流程名称">
                    <Input
                      required
                      value={name}
                      onChange={(event) => setName(event.target.value)}
                    />
                  </Field>
                  <WorkflowDomainField value={businessDomain} onChange={setBusinessDomain} disabled={locked}/>
                  <Field label="流程说明">
                    <Input
                      value={description}
                      onChange={(event) => setDescription(event.target.value)}
                    />
                  </Field>
                </div>
              </div>
              <div hidden={section !== "content"} data-task-section="content">
                <CheckRequirementsForm
                  value={requirements}
                  onChange={setRequirements}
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
