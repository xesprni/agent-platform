/** 计划编辑仅持有当前草稿；目标字段、时间预览与运行触发分离。 */
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { z } from "zod";
import { api, ApiError } from "../../api/client";
import type { JsonObject } from "../../api/contracts";
import {
  Panel,
  Field,
  Feedback,
  Button,
  Toggle,
  Tabs,
  Input,
  Select,
  useToast,
} from "../../components/ui";
import { useMutation } from "../../hooks/useRequest";
import { ScheduleTargetFields } from "./ScheduleTargetFields";
import { ScheduleTimezones } from "./timezones/catalog";
import "./schedules.css";
import { ScheduleDefaults } from "./constants";
import {
  scheduleSchema,
  scheduleTargetLabels,
  scheduleTargetSchema,
  type Schedule,
} from "./types";
import { prepareScheduleParameters } from "./scheduleForm";
import type {
  CreateScheduleRequest,
  UpdateScheduleRequest,
} from "../../api/requests";
import { useAuth } from "../auth/AuthProvider";
export function ScheduleEditor({
  editing,
  workflowOnly = false,
  onSaved,
  onCancel,
  onDirtyChange,
  renderLayout,
}: {
  editing?: Schedule;
  workflowOnly?: boolean;
  onSaved: (schedule: Schedule) => void | Promise<void>;
  onCancel: () => void;
  onDirtyChange?: (dirty: boolean) => void;
  renderLayout?: (parts: {
    navigation: ReactNode;
    footer: ReactNode;
    children: ReactNode;
  }) => ReactNode;
}) {
  const mutation = useMutation();
  const toast = useToast();
  const formId = useId();
  const invalidFocus = useRef(false);
  const [section, setSection] = useState("timing");
  const [attempted, setAttempted] = useState(false);
  const { can } = useAuth();
  const editable = can("edit") && (editing !== undefined || can("execute"));
  const [preview, setPreview] = useState<{
    times: string[];
    timingKey: string;
  }>();
  const [name, setName] = useState(editing?.name ?? "");
  const [target, setTarget] = useState(
    editing?.target_kind ?? "RULE_EVALUATION",
  );
  const [type, setType] = useState(editing?.schedule_type ?? "interval");
  const [interval, setInterval] = useState(
    editing?.interval_seconds ?? ScheduleDefaults.intervalSeconds,
  );
  const [cron, setCron] = useState(editing?.cron_expression ?? "0 * * * *");
  const [timezone, setTimezone] = useState(
    editing?.timezone ?? "Asia/Hong_Kong",
  );
  const [parameters, setParameters] = useState<JsonObject>(
    editing?.parameters ?? {},
  );
  const [timeout, setTimeoutSeconds] = useState(
    editing?.timeout_seconds ?? ScheduleDefaults.timeoutSeconds,
  );
  const [attempts, setAttempts] = useState(
    editing?.max_attempts ?? ScheduleDefaults.maxAttempts,
  );
  const [versionMode, setVersionMode] = useState(
    editing?.version_mode ?? "active",
  );
  const [enabled, setEnabled] = useState(editing?.enabled ?? false);
  const [rawDirty, setRawDirty] = useState<Record<string, boolean>>({});
  const [committed, setCommitted] = useState<Schedule>();
  const creationKey = useRef<string>();
  const [unconfirmedCreation, setUnconfirmedCreation] =
    useState<CreateScheduleRequest>();
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  const draftKey = JSON.stringify({
    name,
    target,
    type,
    interval,
    cron,
    timezone,
    parameters,
    timeout,
    attempts,
    versionMode,
    enabled,
  });
  const initialKey = useRef(draftKey);
  const dirty =
    !committed &&
    (draftKey !== initialKey.current || Object.values(rawDirty).some(Boolean));
  useEffect(() => {
    onDirtyChange?.(dirty);
  }, [dirty, onDirtyChange]);
  const reportRawDirty = (source: string, value: boolean) =>
    setRawDirty((current) =>
      current[source] === value ? current : { ...current, [source]: value },
    );
  const timing = () => ({
    schedule_type: type,
    ...(type === "interval"
      ? { interval_seconds: interval, cron_expression: null }
      : { cron_expression: cron, interval_seconds: null }),
    timezone,
  });
  async function createSchedule(
    body: CreateScheduleRequest,
  ): Promise<Schedule> {
    // 回执可能丢失，核对时始终发送先前的键和完整正文。
    creationKey.current ??= crypto.randomUUID();
    const creation: CreateScheduleRequest = unconfirmedCreation ?? {
      ...body,
      idempotency_key: creationKey.current,
    };
    try {
      return await api.request("/schedules", scheduleSchema, {
        method: "POST",
        body: creation,
      });
    } catch (cause) {
      if (alive.current) {
        const rejected =
          cause instanceof ApiError &&
          cause.status >= 400 &&
          cause.status < 500 &&
          cause.code !== "HTTP_ERROR" &&
          cause.code !== "IDEMPOTENCY_CONFLICT";
        setUnconfirmedCreation(rejected ? undefined : creation);
      }
      throw cause;
    }
  }
  const navigation = (
    <Tabs
      label="计划配置章节"
      value={section}
      onChange={setSection}
      items={[
        { value: "timing", label: "执行安排" },
        { value: "target", label: "目标与输入" },
        { value: "limits", label: "运行限制" },
      ]}
    />
  );
  const footer = (
    <>
      <Button
        form={formId}
        type="submit"
        variant="primary"
        disabled={
          !editable ||
          mutation.pending ||
          !!committed ||
          Object.values(rawDirty).some(Boolean)
        }
      >
        {unconfirmedCreation ? "确认创建结果" : "保存计划"}
      </Button>
      {editing && <Button onClick={onCancel}>取消编辑</Button>}
      <Feedback error={mutation.error} notice={mutation.notice} />
    </>
  );
  const children = (
    <Panel>
      <form
        id={formId}
        className="form-stack schedule-editor"
        onInvalidCapture={(event) => {
          setAttempted(true);
          const control = event.target;
          if (!(control instanceof HTMLElement) || invalidFocus.current) return;
          const targetSection = control.closest<HTMLElement>(
            "[data-schedule-section]",
          )?.dataset.scheduleSection;
          if (targetSection) {
            invalidFocus.current = true;
            setSection(targetSection);
            // Select 的校验输入只承载 HTML 约束；章节显示后聚焦实际触发器。
            requestAnimationFrame(() => {
              const focusTarget =
                control
                  .closest(".ui-select")
                  ?.querySelector<HTMLElement>('[role="combobox"]') ?? control;
              focusTarget.focus();
              invalidFocus.current = false;
            });
          }
        }}
        onSubmit={(event) => {
          event.preventDefault();
          setAttempted(true);
          if (
            !editable ||
            mutation.pending ||
            Object.values(rawDirty).some(Boolean)
          )
            return;
          void mutation.run(async () => {
            let preparedParameters: JsonObject;
            try {
              preparedParameters = prepareScheduleParameters({
                target,
                versionMode,
                parameters,
              });
            } catch (cause) {
              setSection("target");
              throw cause;
            }
            const body = {
              name,
              target_kind: target,
              ...timing(),
              enabled,
              parameters: preparedParameters,
              timeout_seconds: timeout,
              max_attempts: attempts,
              version_mode: versionMode,
            } satisfies CreateScheduleRequest;
            let saved = committed;
            if (!saved && editing) {
              saved = await api.request(
                `/schedules/${editing.id}`,
                scheduleSchema,
                {
                  method: "PATCH",
                  body: {
                    ...body,
                    expected_revision: editing.revision,
                  } satisfies UpdateScheduleRequest,
                },
              );
            } else if (!saved) {
              saved = await createSchedule(body);
            }
            if (!alive.current) return;
            setUnconfirmedCreation(undefined);
            setCommitted(saved);
            onDirtyChange?.(false);
            await onSaved(saved);
            toast.notify("计划已保存");
          });
        }}
      >
        <fieldset
          disabled={
            !editable ||
            mutation.pending ||
            !!committed ||
            !!unconfirmedCreation
          }
          className="form-stack"
        >
          <legend className="sr-only">计划配置</legend>
          <section
            data-schedule-section="timing"
            hidden={section !== "timing"}
            className="form-stack"
          >
            <h2 className="schedule-section-title">执行安排</h2>
            <div className="form-grid">
              <Field label="名称">
                <Input
                  required
                  maxLength={ScheduleDefaults.maxNameLength}
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                />
              </Field>
              <Field label="目标类型">
                <Select
                  value={target}
                  disabled={Object.values(rawDirty).some(Boolean)}
                  onChange={(event) =>
                    setTarget(scheduleTargetSchema.parse(event.target.value))
                  }
                >
                  {scheduleTargetSchema.options
                    .filter(
                      (item) =>
                        !workflowOnly ||
                        item === "RULE_EVALUATION" ||
                        item === editing?.target_kind,
                    )
                    .map((item) => (
                      <option key={item} value={item}>
                        {scheduleTargetLabels[item]}
                      </option>
                    ))}
                </Select>
              </Field>
            </div>
            <div className="form-grid">
              <Field label="计划类型">
                <Select
                  value={type}
                  onChange={(event) =>
                    setType(event.target.value === "cron" ? "cron" : "interval")
                  }
                >
                  <option value="interval">固定间隔</option>
                  <option value="cron">Cron表达式</option>
                </Select>
              </Field>
              <Field
                label="时区"
                help="使用完整IANA时区标识，夏令时变化按所选区域处理。"
              >
                <Select
                  required
                  searchable
                  searchPlaceholder="搜索时区"
                  options={ScheduleTimezones.options}
                  value={timezone}
                  onChange={(event) => setTimezone(event.target.value)}
                />
              </Field>
            </div>
            {type === "interval" ? (
              <Field label="间隔（秒）">
                <Input
                  required
                  type="number"
                  min="1"
                  max={ScheduleDefaults.maxWindowSeconds}
                  value={interval}
                  onChange={(event) => setInterval(Number(event.target.value))}
                />
              </Field>
            ) : (
              <Field label="Cron（分 时 日 月 星期）">
                <Input
                  required
                  maxLength={ScheduleDefaults.maxCronLength}
                  value={cron}
                  onChange={(event) => setCron(event.target.value)}
                />
              </Field>
            )}
            <Button
              type="button"
              disabled={mutation.pending}
              onClick={() =>
                void mutation.run(async () =>
                  setPreview({
                    ...(await api.request(
                      "/schedules/preview",
                      z.object({ times: z.array(z.string()) }),
                      { method: "POST", body: timing() },
                    )),
                    timingKey: JSON.stringify(timing()),
                  }),
                )
              }
            >
              预览未来执行时刻
            </Button>
            {preview && preview.timingKey === JSON.stringify(timing()) && (
              <ol aria-label="未来执行时刻">
                {preview.times.map((time) => (
                  <li key={time}>
                    <time dateTime={time}>{time.replace("T", " ")}</time>
                  </li>
                ))}
              </ol>
            )}
          </section>
          <section
            data-schedule-section="target"
            hidden={section !== "target"}
            className="form-stack"
          >
            <h2 className="schedule-section-title">目标与输入</h2>
            <ScheduleTargetFields
              target={target}
              versionMode={versionMode}
              value={parameters}
              onChange={setParameters}
              onRawDirtyChange={reportRawDirty}
              showErrors={attempted}
            />
          </section>
          <section
            data-schedule-section="limits"
            hidden={section !== "limits"}
            className="form-stack"
          >
            <h2 className="schedule-section-title">运行限制</h2>
            <div className="form-grid">
              <Field
                label="本轮执行时限（秒）"
                help="整轮计划执行的总时限，与模型单次请求或连接超时分别计算。"
              >
                <Input
                  type="number"
                  min="1"
                  max={ScheduleDefaults.maxTimeoutSeconds}
                  required
                  value={timeout}
                  onChange={(event) =>
                    setTimeoutSeconds(Number(event.target.value))
                  }
                />
              </Field>
              <Field
                label="最大尝试次数"
                help="包含第一次执行；仅按计划任务的重试规则处理，不代表可以重复已产生未知外部效果的操作。"
              >
                <Input
                  type="number"
                  min="1"
                  max={ScheduleDefaults.attemptsLimit}
                  required
                  value={attempts}
                  onChange={(event) => setAttempts(Number(event.target.value))}
                />
              </Field>
              <Field
                label="版本策略"
                help="当前版本表示每轮采用当时已发布版本；已开始的运行继续使用接受时固定的快照。"
              >
                <Select
                  value={versionMode}
                  onChange={(event) =>
                    setVersionMode(
                      event.target.value === "fixed" ? "fixed" : "active",
                    )
                  }
                >
                  <option value="active">创建 run 时固定当前发布版本</option>
                  <option value="fixed">参数内指定固定版本</option>
                </Select>
              </Field>
            </div>
            <Toggle
              checked={enabled}
              label="启用计划"
              description="只修改当前草稿，保存后生效。"
              onCheckedChange={setEnabled}
            />
          </section>
        </fieldset>
      </form>
      {Object.values(rawDirty).some(Boolean) && (
        <p role="status">请应用或恢复尚未应用的 JSON 后再保存。</p>
      )}
      {unconfirmedCreation && (
        <p role="status">创建结果待确认。确认后可在计划详情中编辑。</p>
      )}
      {committed && (
        <p role="status">
          计划已提交。若读取失败，请
          <Button
            type="button"
            disabled={mutation.pending}
            onClick={() =>
              void mutation.run(async () => {
                await onSaved(committed);
              })
            }
          >
            重新读取已保存计划
          </Button>
          ，不会再次保存。
        </p>
      )}
      {!editable && <p className="muted">当前账号无保存此计划的权限。</p>}
    </Panel>
  );
  return renderLayout ? (
    renderLayout({ navigation, footer, children })
  ) : (
    <>
      {navigation}
      {children}
      <div className="schedule-editor-footer">{footer}</div>
    </>
  );
}
