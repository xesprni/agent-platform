import { Reference } from "../../components/DebugMode";
/** Skill绑定按数组顺序显式排序；资源、固定修订和正文预览分别读取。 */
import { usePagination } from "../../hooks/usePagination";
import { useCallback, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  Field,
  Loading,
  Pagination,
  Button,
  Toggle,
  Select,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { resourceApi } from "../resources/api";
import { ResourceRevisionPicker } from "../resources/ResourceRevisionPicker";
import { SkillRevisionPreview } from "./SkillRevisionPreview";
import { useSkillMetadata, type SkillMetadataState } from "./useSkillMetadata";
import type { AgentConfig } from "./types";
import "./agent-bindings.css";

class SkillBindingLimits {
  static readonly maximum = 20;
}
export function AgentSkillFields({
  config,
  onChange,
}: {
  config: AgentConfig;
  onChange: (config: AgentConfig) => void;
}) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const [selectedId, setSelectedId] = useState("");
  const moveButtons = useRef(new Map<string, HTMLButtonElement>());
  const moveFocus = useRef<{ skillId: string; direction: number }>();
  useLayoutEffect(() => {
    const pending = moveFocus.current;
    if (!pending) return;
    moveFocus.current = undefined;
    const primary = moveButtons.current.get(
      `${pending.skillId}:${pending.direction}`,
    );
    const fallback = moveButtons.current.get(
      `${pending.skillId}:${-pending.direction}`,
    );
    // DOM重排可能丢焦点；到达边界后转到反方向按钮，避免聚焦已禁用控件。
    (primary?.disabled ? fallback : primary)?.focus();
  }, [config.skills]);
  const rememberMoveButton = (
    key: string,
    button: HTMLButtonElement | null,
  ) => {
    if (button) moveButtons.current.set(key, button);
    else moveButtons.current.delete(key);
  };
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        resourceApi.list("skills", { page, pageSize }, signal),
      [page, pageSize],
    ),
  );
  const skillIds = useMemo(
    () => config.skills.map((skill) => skill.skill_id),
    [config.skills],
  );
  const metadata = useSkillMetadata({
    ids: skillIds,
    directory: query.data?.items,
    directoryLoading: query.loading,
  });
  const selected = query.data?.items.find((item) => item.id === selectedId);
  const canAdd =
    selected?.enabled &&
    config.skills.length < SkillBindingLimits.maximum &&
    !config.skills.some((item) => item.skill_id === selected.id);
  const update = (
    index: number,
    next: Partial<AgentConfig["skills"][number]>,
  ) =>
    onChange({
      ...config,
      skills: config.skills.map((item, position) =>
        position === index ? { ...item, ...next } : item,
      ),
    });
  const move = (index: number, direction: number) => {
    const target = index + direction;
    if (target < 0 || target >= config.skills.length) return;
    const skills = [...config.skills];
    moveFocus.current = { skillId: skills[index].skill_id, direction };
    [skills[index], skills[target]] = [skills[target], skills[index]];
    onChange({ ...config, skills });
  };
  return (
    <div className="form-stack">
      <p className="muted">
        固定正文修订，并按此顺序呈现启用的工作方法。Skills不能授予工具权限。
        <Link to="/skills">管理 Skills 资源</Link>
      </p>
      <Loading {...query} retry={query.reload} />
      <div className="toolbar">
        <Field label="选择已登记 Skill">
          <Select
            value={selectedId}
            onChange={(event) => setSelectedId(event.target.value)}
          >
            <option value="">请选择 Skill</option>
            {query.data?.items.map((item) => (
              <option
                key={item.id}
                value={item.id}
                disabled={
                  !item.enabled ||
                  config.skills.some((binding) => binding.skill_id === item.id)
                }
              >
                {item.name} · r{item.revision}
                {!item.enabled ? "（停用）" : ""}
              </option>
            ))}
          </Select>
        </Field>
        <Button
          type="button"
          disabled={!canAdd}
          onClick={() => {
            if (!selected || !canAdd) return;
            onChange({
              ...config,
              skills: [
                ...config.skills,
                {
                  skill_id: selected.id,
                  revision: selected.revision,
                  enabled: true,
                },
              ],
            });
            setSelectedId("");
          }}
        >
          添加 Skill
        </Button>
      </div>
      {query.data && (
        <Pagination
          pageSize={pageSize}
          onPageSizeChange={setPageSize}
          page={page}
          total={query.data.total}
          onChange={setPage}
        />
      )}
      {!config.skills.length && (
        <p className="empty">
          尚未绑定 Skill。选择资源后可查看正文、固定修订并调整顺序。
        </p>
      )}
      {config.skills.map((skill, index) => (
        <section
          className="agent-binding"
          key={skill.skill_id}
          aria-label={`Skill ${index + 1}`}
        >
          <div className="toolbar">
            <h3>{skillName(metadata.entries.get(skill.skill_id), index)}</h3>
            <code className="agent-binding-id">
              <Reference value={skill.skill_id} />
            </code>
            <span className="spacer" />
            <Button
              type="button"
              aria-label={`上移 Skill ${index + 1}`}
              ref={(button) =>
                rememberMoveButton(`${skill.skill_id}:-1`, button)
              }
              disabled={index === 0}
              onClick={() => move(index, -1)}
            >
              上移
            </Button>
            <Button
              type="button"
              aria-label={`下移 Skill ${index + 1}`}
              ref={(button) =>
                rememberMoveButton(`${skill.skill_id}:1`, button)
              }
              disabled={index === config.skills.length - 1}
              onClick={() => move(index, 1)}
            >
              下移
            </Button>
            <Button
              type="button"
              aria-label={`移除 Skill ${index + 1}`}
              onClick={() =>
                onChange({
                  ...config,
                  skills: config.skills.filter(
                    (_, position) => position !== index,
                  ),
                })
              }
            >
              移除
            </Button>
          </div>
          <SkillMetadataNotice
            state={metadata.entries.get(skill.skill_id)}
            onRetry={() => metadata.retry(skill.skill_id)}
          />
          <Toggle
            checked={skill.enabled}
            label={`启用 Skill ${index + 1}`}
            description="保存 Agent 配置后生效。"
            onCheckedChange={(enabled) => update(index, { enabled })}
          />
          <SkillRevisionControls
            key={`${skill.skill_id}:${skill.revision}`}
            skillId={skill.skill_id}
            revision={skill.revision}
            label={`Skill ${index + 1} 固定修订`}
            onChange={(revision) => update(index, { revision })}
          />
        </section>
      ))}
    </div>
  );
}

function skillName(
  state: SkillMetadataState | undefined,
  index: number,
): string {
  return state?.status === "ready" ? state.value.name : `Skill ${index + 1}`;
}

/** 资源当前启停与绑定启用是不同事实；元数据失败不删除或换版固定绑定。 */
function SkillMetadataNotice({
  state,
  onRetry,
}: {
  state: SkillMetadataState | undefined;
  onRetry: () => void;
}) {
  if (state?.status === "ready")
    return state.value.enabled ? null : (
      <p role="status" className="muted">
        当前资源已停用；固定正文仍可查看，发布与执行须通过服务端校验。
      </p>
    );
  return (
    <Loading
      loading={!state}
      error={
        state?.status === "error"
          ? `资源信息不可用：${state.message}。固定绑定已保留，请核对资源后重试。`
          : undefined
      }
      retry={onRetry}
    />
  );
}

function SkillRevisionControls({
  skillId,
  revision,
  label,
  onChange,
}: {
  skillId: string;
  revision: number;
  label: string;
  onChange: (revision: number) => void;
}) {
  const [open, setOpen] = useState(false);
  const [selecting, setSelecting] = useState(false);
  return (
    <>
      <div className="toolbar">
        <span>固定修订 r{revision}</span>
        <Button
          type="button"
          aria-expanded={selecting}
          onClick={() => setSelecting((value) => !value)}
        >
          {selecting ? "收起修订选择" : "更换修订"}
        </Button>
      </div>
      {selecting && (
        <ResourceRevisionPicker
          kind="skills"
          assetId={skillId}
          revision={revision}
          label={label}
          onChange={onChange}
        />
      )}
      <Button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        {open ? "收起正文" : "查看固定正文与差异"}
      </Button>
      {open && <SkillRevisionPreview skillId={skillId} revision={revision} />}
    </>
  );
}
