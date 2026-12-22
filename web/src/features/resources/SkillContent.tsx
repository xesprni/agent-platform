/** 固定修订包只读浏览；代码与Markdown使用同一份已读取文件，不回退latest。 */
import { useId } from "react";
import { SkillPackageWorkspace } from "./SkillPackageWorkspace";
import type { SkillTextFile } from "./skillPackage";

export function SkillContentView({
  text,
  files = [],
  documentKey,
}: {
  text: string;
  files?: SkillTextFile[];
  documentKey?: string;
}) {
  const session = useId();
  return (
    <SkillPackageWorkspace
      value={{ content: text, files }}
      readOnly
      documentKey={documentKey ?? `skill-reading:${session}`}
    />
  );
}
