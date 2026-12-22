/** Skill 正文复用资源安全 Markdown 预览；双修订差异保留原始逐行内容。 */
import { useState } from "react";
import { Button } from "../../components/ui";
import {
  ResourceRevisionContent,
  ResourceRevisionPicker,
  SkillRevisionComparison,
} from "../resources";

export function SkillRevisionPreview({
  skillId,
  revision,
}: {
  skillId: string;
  revision: number;
}) {
  const [comparison, setComparison] = useState<number>();
  return (
    <div className="form-stack">
      <ResourceRevisionContent
        kind="skills"
        assetId={skillId}
        revision={revision}
      />
      <Button
        type="button"
        aria-expanded={comparison !== undefined}
        onClick={() =>
          setComparison((value) => (value === undefined ? revision : undefined))
        }
      >
        {comparison === undefined ? "比较其他修订" : "收起修订比较"}
      </Button>
      {comparison !== undefined && (
        <>
          <ResourceRevisionPicker
            kind="skills"
            assetId={skillId}
            revision={comparison}
            label="比较目标修订"
            onChange={setComparison}
          />
          <SkillRevisionComparison
            key={`${skillId}:${revision}:${comparison}`}
            assetId={skillId}
            before={revision}
            after={comparison}
          />
        </>
      )}
    </div>
  );
}
