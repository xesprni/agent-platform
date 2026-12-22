/** 展示已固定到调用配置的完整资源正文，不重读当前版本、不执行 Skill 内容。 */
import { JsonDetails } from "../../components/ui";
import { SkillContentView } from "./SkillContent";
import { skillPackageSchema } from "./skillPackage";
export function ResourceSnapshotContent({
  kind,
  config,
  documentKey,
}: {
  kind: "model-connections" | "skills";
  config: Record<string, unknown>;
  documentKey: string;
}) {
  const skill =
    kind === "skills" ? skillPackageSchema.safeParse(config) : undefined;
  return (
    <>
      {skill?.success && (
        <SkillContentView
          text={skill.data.content}
          files={skill.data.files}
          documentKey={documentKey}
        />
      )}
      {skill && !skill.success && (
        <p role="alert">
          Skill 文件包无法解析；原始快照已保留，请检查后重新绑定。
        </p>
      )}
      <JsonDetails title="完整固定快照" value={config} />
    </>
  );
}
