/** 创建有稳定operation_id；结果未知时冻结原命令，只核验原保存事实。 */
import { useRef, useState } from "react";
import { api, ApiError } from "../../api/client";
import {
  Button,
  Field,
  Input,
  Textarea,
  Toggle,
  Feedback,
} from "../../components/ui";
import { useMutation } from "../../hooks/useRequest";
import { ResourceSelect } from "./ResourceSelect";
import {
  workflowTriggerSchema,
  type WorkflowTrigger,
  type TriggerKind,
  type CreateTriggerRequest,
  type UpdateTriggerRequest,
} from "./contracts";
export function TriggerEditor({
  kind,
  editing,
  onSaved,
  onDirtyChange,
}: {
  kind: TriggerKind;
  editing?: WorkflowTrigger;
  onSaved: (value: WorkflowTrigger) => void;
  onDirtyChange: (value: boolean) => void;
}) {
  const [name, setName] = useState(editing?.name ?? "");
  const [description, setDescription] = useState(editing?.description ?? "");
  const [policyId, setPolicyId] = useState(editing?.policy_id ?? "");
  const [applicationId, setApplicationId] = useState(
    editing?.application_id ?? "",
  );
  const [enabled, setEnabled] = useState(editing?.enabled ?? false);
  const [unknown, setUnknown] = useState(false);
  const operationId = useRef(crypto.randomUUID());
  const posted = useRef<CreateTriggerRequest | UpdateTriggerRequest>();
  const mutation = useMutation();
  const changed = () => onDirtyChange(true);
  return (
    <form
      className="form-stack"
      onChange={changed}
      onSubmit={(event) => {
        event.preventDefault();
        void mutation.run(async () => {
          const body =
            posted.current ??
            (editing
              ? ({
                  expected_revision: editing.revision,
                  name: name.trim(),
                  description,
                  enabled,
                } satisfies UpdateTriggerRequest)
              : ({
                  operation_id: operationId.current,
                  kind,
                  name: name.trim(),
                  description,
                  policy_id: policyId,
                  application_id: applicationId,
                  enabled,
                } satisfies CreateTriggerRequest));
          posted.current = body;
          let saved: WorkflowTrigger;
          try {
            if (editing && unknown) {
              saved = await api.request(
                `/workflow-triggers/${editing.id}`,
                workflowTriggerSchema,
              );
              if (
                saved.revision !== editing.revision + 1 ||
                saved.name.trim() !== String(body.name).trim() ||
                saved.description !== description ||
                saved.enabled !== enabled
              )
                throw new Error(
                  "暂未确认原修改，请刷新详情核对，当前草稿已保留。",
                );
            } else
              saved = await api.request(
                `/workflow-triggers${editing ? `/${editing.id}` : ""}`,
                workflowTriggerSchema,
                { method: editing ? "PATCH" : "POST", body },
              );
          } catch (error) {
            if (!(error instanceof ApiError && error.status < 500))
              setUnknown(true);
            else {
              posted.current = undefined;
              setUnknown(false);
            }
            throw error;
          }
          onDirtyChange(false);
          onSaved(saved);
        }, "触发器已保存");
      }}
    >
      <fieldset className="form-stack" disabled={mutation.pending || unknown}>
        <Field label="实例名称">
          <Input
            required
            maxLength={160}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </Field>
        <Field label="说明">
          <Textarea
            maxLength={1000}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
          />
        </Field>
        {editing ? (
          <p>
            关联 Workflow：{editing.policy_name}；接入应用：
            {editing.application_name}。绑定在创建时固定。
          </p>
        ) : (
          <>
            <ResourceSelect
              resource="policies"
              label="关联 Workflow"
              value={policyId}
              onChange={(id) => {
                setPolicyId(id);
                changed();
              }}
            />
            <ResourceSelect
              resource="applications"
              label="接入应用"
              value={applicationId}
              onChange={(id) => {
                setApplicationId(id);
                changed();
              }}
            />
          </>
        )}
        <Toggle
          label="启用触发器"
          checked={enabled}
          onCheckedChange={(next) => {
            setEnabled(next);
            changed();
          }}
        />
        <p className="muted">
          启用前须发布
          Workflow。外部调用使用接入应用的长期凭据；脚本、Skill、策略、Agent 与
          MCP 都在 Workflow 内编排。
        </p>
      </fieldset>
      {unknown && (
        <p role="status">
          上次保存结果待核验，原命令已保留；不会自动创建另一个实例。
        </p>
      )}
      <Feedback error={mutation.error} />
      <Button
        type="submit"
        disabled={
          mutation.pending ||
          (!editing && !unknown && (!policyId || !applicationId))
        }
      >
        {mutation.pending
          ? "正在保存…"
          : unknown
            ? "核验保存结果"
            : "保存触发器"}
      </Button>
    </form>
  );
}
