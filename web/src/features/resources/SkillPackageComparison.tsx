/** 两个固定文本包的有界比较；先选变更文件，再查看差异或任一侧正文。 */
import { useMemo, useState } from "react";
import {
  CodeBlock,
  Field,
  MarkdownPreview,
  Select,
  Tabs,
} from "../../components/ui";
import {
  CodeEditor,
  codeLanguage,
} from "../../components/code-editor/CodeEditor";
import { textContentDiff } from "../../components/code-editor/textDiff";
import { skillPackageFiles, type SkillPackageDraft } from "./skillPackage";

export interface SkillFileChange {
  path: string;
  status: "added" | "removed" | "changed" | "unchanged";
  before?: string;
  after?: string;
}

export function compareSkillPackages(
  before: SkillPackageDraft,
  after: SkillPackageDraft,
): SkillFileChange[] {
  const previous = new Map(
    skillPackageFiles(before).map((file) => [file.path, file.content]),
  );
  const next = new Map(
    skillPackageFiles(after).map((file) => [file.path, file.content]),
  );
  return [...new Set([...previous.keys(), ...next.keys()])].map((path) => ({
    path,
    before: previous.get(path),
    after: next.get(path),
    status: !previous.has(path)
      ? "added"
      : !next.has(path)
        ? "removed"
        : previous.get(path) !== next.get(path)
          ? "changed"
          : "unchanged",
  }));
}

const labels: Record<SkillFileChange["status"], string> = {
  added: "新增",
  removed: "删除",
  changed: "修改",
  unchanged: "一致",
};

export function SkillPackageComparison({
  before,
  after,
  documentKey,
  beforeRevision,
  afterRevision,
}: {
  before: SkillPackageDraft;
  after: SkillPackageDraft;
  documentKey: string;
  beforeRevision: number;
  afterRevision: number;
}) {
  const changes = useMemo(
    () => compareSkillPackages(before, after),
    [before, after],
  );
  const [selected, setSelected] = useState(
    () =>
      (changes.find((file) => file.status !== "unchanged") ?? changes[0]).path,
  );
  const [side, setSide] = useState<"diff" | "before" | "after">("diff");
  const file = changes.find((entry) => entry.path === selected) ?? changes[0];
  const difference =
    file.before === undefined
      ? (file.after ?? "")
          .split("\n")
          .map((line) => `+ ${line}`)
          .join("\n")
      : file.after === undefined
        ? file.before
            .split("\n")
            .map((line) => `- ${line}`)
            .join("\n")
        : textContentDiff({ before: file.before, after: file.after });
  const text = side === "before" ? file.before : file.after;
  return (
    <section className="skill-package-comparison" aria-label="Skill修订差异">
      <p className="muted">
        新增 {changes.filter((entry) => entry.status === "added").length} · 删除{" "}
        {changes.filter((entry) => entry.status === "removed").length} · 修改{" "}
        {changes.filter((entry) => entry.status === "changed").length}
      </p>
      <Field label="比较文件">
        <Select
          value={file.path}
          onChange={(event) => setSelected(event.target.value)}
          popupWidth="wide"
        >
          {changes.map((entry) => (
            <option key={entry.path} value={entry.path}>
              {labels[entry.status]} · {entry.path}
            </option>
          ))}
        </Select>
      </Field>
      <Tabs
        label="文件比较视图"
        value={side}
        onChange={setSide}
        items={[
          { value: "diff", label: "差异" },
          { value: "before", label: `基线 r${beforeRevision}` },
          { value: "after", label: `目标 r${afterRevision}` },
        ]}
      />
      {side === "diff" ? (
        <CodeBlock text={difference} />
      ) : text === undefined ? (
        <p role="status">此修订不包含该文件。</p>
      ) : codeLanguage(file.path) === "markdown" ? (
        <MarkdownPreview text={text} />
      ) : (
        <CodeEditor
          documentId={`${documentKey}:${side}:${file.path}`}
          language={codeLanguage(file.path)}
          value={text}
          label={`固定文件 ${file.path}`}
          readOnly
        />
      )}
    </section>
  );
}
