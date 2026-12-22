/** 应用资料持有独立编辑基线；凭证修订不覆盖草稿，资料外部变化继续使用原CAS。 */
import { useEffect, useRef, useState } from "react";
import type { Application } from "./contracts";
import { applicationSchema } from "./contracts";
import type { UpdateApplicationRequest } from "./requests";
import { api } from "../../api/client";
import {
  ConfirmationDialog,
  Field,
  Input,
  Textarea,
} from "../../components/ui";
import { ManagedForm } from "../management/ManagedForm";

interface ApplicationProfileProps {
  application: Application;
  disabled: boolean;
  disabledReason?: string;
  reload: () => Promise<void>;
  onDirty: (dirty: boolean) => void;
}

type ProfileBaseline = Pick<Application, "name" | "description" | "revision">;
function profileBaseline(application: Application): ProfileBaseline {
  return {
    name: application.name,
    description: application.description,
    revision: application.revision,
  };
}
function sameProfile(left: ProfileBaseline, right: ProfileBaseline): boolean {
  return (
    left.name === right.name &&
    (left.description ?? "") === (right.description ?? "")
  );
}

/** 重置只作用于本章节，其他章节的幂等标识、未知结果与输入保持挂载。 */
export function ApplicationProfile(props: ApplicationProfileProps) {
  const [generation, setGeneration] = useState(0);
  return (
    <ProfileEditor
      key={generation}
      {...props}
      onReset={() => setGeneration((current) => current + 1)}
    />
  );
}

function ProfileEditor({
  application,
  disabled,
  disabledReason,
  reload,
  onDirty,
  onReset,
}: ApplicationProfileProps & { onReset: () => void }) {
  const [baseline, setBaseline] = useState(() => profileBaseline(application));
  const [name, setName] = useState(application.name);
  const [description, setDescription] = useState(application.description ?? "");
  const [discardOpen, setDiscardOpen] = useState(false);
  const committed = useRef(false);
  const dirty =
    name !== baseline.name || description !== (baseline.description ?? "");
  const remoteChanged =
    application.revision > baseline.revision &&
    !sameProfile(application, baseline);
  // 干净资料可跟随权威读取；有草稿时固定基线，不能把新revision套进旧字段。
  useEffect(() => {
    if (dirty || application.revision <= baseline.revision) return;
    setBaseline(profileBaseline(application));
    setName(application.name);
    setDescription(application.description ?? "");
  }, [application, baseline.revision, dirty]);
  useEffect(() => {
    onDirty(dirty);
  }, [dirty, onDirty]);
  return (
    <>
      <ConfirmationDialog
        open={discardOpen}
        contextKey={`${application.id}:${application.revision}`}
        title="放弃应用本地修改"
        confirmLabel="重读并放弃修改"
        onClose={() => setDiscardOpen(false)}
        onConfirm={async () => {
          await reload();
          onReset();
        }}
      />
      <ManagedForm
        disabled={disabled}
        disabledReason={disabledReason}
        label="保存应用信息"
        layout="workspace"
        discard={{ hasChanges: dirty, onRequest: () => setDiscardOpen(true) }}
        action={async () => {
          await api.request(
            `/applications/${application.id}`,
            applicationSchema,
            {
              method: "PATCH",
              body: {
                // 只有资料字段与原基线一致时，凭证等独立修改产生的新修订才可安全采用。
                expected_revision:
                  !remoteChanged && application.revision >= baseline.revision
                    ? application.revision
                    : baseline.revision,
                name,
                description,
              } satisfies UpdateApplicationRequest,
            },
          );
          committed.current = true;
        }}
        verify={async () => {
          await reload();
          if (committed.current) {
            onDirty(false);
            onReset();
          }
        }}
      >
        {remoteChanged && dirty && (
          <p role="status">
            应用信息已被其他操作更新，当前输入已保留；保存仍按原修订校验。可放弃本章节修改后读取最新资料。
          </p>
        )}
        <Field label="应用名称">
          <Input
            required
            maxLength={120}
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
        </Field>
        <Field label="用途说明">
          <Textarea
            maxLength={1000}
            value={description}
            onChange={(event) => setDescription(event.target.value)}
          />
        </Field>
      </ManagedForm>
    </>
  );
}
