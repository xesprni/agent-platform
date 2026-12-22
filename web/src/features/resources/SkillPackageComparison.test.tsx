/** 固定包按文件比较新增/删除/修改，正文差异不改变绑定或选择latest。 */
import { afterEach, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { chooseSelect } from "../../test-support/select";
import {
  compareSkillPackages,
  SkillPackageComparison,
} from "./SkillPackageComparison";
import type { SkillPackageDraft } from "./skillPackage";

afterEach(cleanup);
const before: SkillPackageDraft = {
  content: "root",
  files: [
    { path: "gone.py", content: "removed" },
    { path: "change.py", content: "old" },
  ],
};
const after: SkillPackageDraft = {
  content: "root",
  files: [
    { path: "new.py", content: "added" },
    { path: "change.py", content: "new" },
  ],
};

it("同一路径区分缺失、空正文、修改和一致", () => {
  const files = compareSkillPackages(before, after);
  expect(files.map(({ path, status }) => ({ path, status }))).toEqual([
    { path: "SKILL.md", status: "unchanged" },
    { path: "gone.py", status: "removed" },
    { path: "change.py", status: "changed" },
    { path: "new.py", status: "added" },
  ]);
  expect(
    compareSkillPackages(
      { content: "root", files: [] },
      { content: "root", files: [{ path: "empty.txt", content: "" }] },
    )[1].status,
  ).toBe("added");
});

it("选择变更文件后展示对应差异，新增不伪造成删除空行", async () => {
  render(
    <SkillPackageComparison
      before={before}
      after={after}
      documentKey="skill:r1-r2"
      beforeRevision={1}
      afterRevision={2}
    />,
  );
  expect(screen.getByText("新增 1 · 删除 1 · 修改 1")).toBeVisible();
  expect(screen.getByText("- removed")).toBeVisible();
  await chooseSelect("比较文件", "新增 · new.py");
  expect(screen.getByText("+ added")).toBeVisible();
  await chooseSelect("比较文件", "修改 · change.py");
  expect(screen.getByText(/- old\s+\+ new/)).toBeVisible();
});
