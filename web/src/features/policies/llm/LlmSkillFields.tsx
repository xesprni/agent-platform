import { Reference, DebugOnly } from "../../../components/DebugMode";
/** 只管理本节点的 Skill 选择、顺序和固定版本预览。 */
import type { PolicyBundle } from "../../../api/contracts";
import type {
  PolicyAssetBinding,
  PolicyLlmConfig,
} from "../../../api/llmContracts";
import { llmMaxSkills } from "../../../api/generated/llmDefaults";
import { Button, Disclosure } from "../../../components/ui";
import { ResourceSnapshotContent } from "../../resources";
import { AssetBindingPicker } from "./AssetBindingPicker";

interface LlmSkillFieldsProps {
  bundle: PolicyBundle;
  llm: PolicyLlmConfig;
  preferSkill: boolean;
  disabled: boolean;
  update: (llm: PolicyLlmConfig) => void;
  onBind: (binding: PolicyAssetBinding) => void;
}

export function LlmSkillFields({
  bundle,
  llm,
  preferSkill,
  disabled,
  update,
  onBind,
}: LlmSkillFieldsProps) {
  const missing = llm.skills.some((alias) => !bundle.skill_bindings?.[alias]);
  return (
    <Disclosure
      deferMount
      defaultOpen={(preferSkill && !llm.skills.length) || missing}
      title={
        llm.skills.length
          ? `Skill · ${llm.skills.length} 个固定修订`
          : preferSkill
            ? "使用 Skill"
            : "添加 Skill（可选）"
      }
    >
      <p className="muted">
        模型依次阅读技能说明和附件，不执行脚本。工具需单独授权。
      </p>
      {llm.skills.map((alias, index) => {
        const binding = bundle.skill_bindings?.[alias];
        return (
          <section
            key={alias}
            className="policy-llm-skill"
            aria-label={`Skill ${alias}`}
          >
            <strong>
              {index + 1}.{" "}
              {binding ? (
                <>
                  <Reference value={binding.asset_id} /> · r{binding.revision}
                </>
              ) : (
                `${alias}（绑定缺失）`
              )}
            </strong>
            {binding && (
              <DebugOnly>
                <small className="muted">
                  {" "}
                  · {binding.digest.slice(0, 12)}
                </small>
              </DebugOnly>
            )}
            <div className="toolbar">
              <Button
                disabled={disabled || index === 0}
                onClick={() => {
                  const skills = [...llm.skills];
                  [skills[index - 1], skills[index]] = [
                    skills[index],
                    skills[index - 1],
                  ];
                  update({ ...llm, skills });
                }}
              >
                上移 Skill
              </Button>
              <Button
                disabled={disabled}
                onClick={() =>
                  update({
                    ...llm,
                    skills: llm.skills.filter((item) => item !== alias),
                  })
                }
              >
                移除 Skill
              </Button>
            </div>
            {binding && (
              <Disclosure title="查看 Skill 完整内容" keepMounted={false}>
                <ResourceSnapshotContent
                  kind="skills"
                  config={binding.config}
                  documentKey={`skill:${binding.asset_id}:${binding.revision}`}
                />
              </Disclosure>
            )}
          </section>
        );
      })}
      {llm.skills.length < llmMaxSkills && (
        <AssetBindingPicker
          kind="skills"
          disabled={disabled}
          onApply={onBind}
        />
      )}
    </Disclosure>
  );
}
