/** 业务交互使用编辑器替身隔离包状态；真实编辑器另由CodeEditorSurface测试与浏览器验收。 */
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { Textarea } from "../../components/controls";
import { SkillPackageWorkspace } from "./SkillPackageWorkspace";
import type { SkillPackageDraft } from "./skillPackage";

vi.mock("../../components/code-editor/CodeEditor", async () => ({
  ...(await vi.importActual<
    typeof import("../../components/code-editor/types")
  >("../../components/code-editor/types")),
  CodeEditor: ({
    label,
    value,
    documentId,
    readOnly,
    onChange,
  }: import("../../components/code-editor/types").CodeEditorProps) => (
    <Textarea
      aria-label={label}
      value={value}
      readOnly={readOnly}
      onChange={(event) => {
        if (!readOnly) onChange?.(event.target.value, documentId);
      }}
    />
  ),
}));
afterEach(cleanup);
const initial: SkillPackageDraft = {
  content: "# 入口\n[字段](references/fields.md)",
  files: [
    { path: "references/fields.md", content: "# 字段说明" },
    { path: "scripts/main.py", content: "print('original')" },
  ],
};

it("修改脚本后切文件保稿，Markdown引用定位当前包文件", async () => {
  const user = userEvent.setup();
  function Workspace() {
    const [value, setValue] = useState(initial);
    return (
      <SkillPackageWorkspace
        value={value}
        initialValue={initial}
        documentKey="skill-a:r1"
        onChange={setValue}
      />
    );
  }
  render(<Workspace />);
  await user.click(screen.getByRole("button", { name: "scripts/main.py" }));
  fireEvent.change(
    screen.getByRole("textbox", { name: "文件内容 scripts/main.py" }),
    { target: { value: "print('changed')" } },
  );
  await user.click(screen.getByRole("button", { name: "SKILL.md" }));
  await user.click(screen.getByRole("tab", { name: "预览" }));
  await user.click(screen.getByRole("link", { name: "字段" }));
  expect(screen.getByRole("heading", { name: "字段说明" })).toBeVisible();
  await user.click(screen.getByRole("button", { name: /scripts\/main.py/ }));
  expect(
    screen.getByRole("textbox", { name: "文件内容 scripts/main.py" }),
  ).toHaveValue("print('changed')");
});

it("新建文件路径就地校验，取消删除保留，确认删除只改草稿", async () => {
  const user = userEvent.setup();
  const changes = vi.fn();
  function Workspace() {
    const [value, setValue] = useState(initial);
    return (
      <SkillPackageWorkspace
        value={value}
        documentKey="skill-a:r1"
        onChange={(next) => {
          changes(next);
          setValue(next);
        }}
      />
    );
  }
  render(<Workspace />);
  await user.click(screen.getAllByRole("button", { name: "新建文件" })[0]);
  await user.type(screen.getByLabelText("文件路径"), "../bad.py");
  await user.click(screen.getByRole("button", { name: "创建文件" }));
  expect(screen.getByText(/路径不能包含/)).toBeVisible();
  expect(changes).not.toHaveBeenCalled();
  await user.clear(screen.getByLabelText("文件路径"));
  await user.type(screen.getByLabelText("文件路径"), "scripts/new.py");
  await user.click(screen.getByRole("button", { name: "创建文件" }));
  expect(
    screen.getByRole("textbox", { name: "文件内容 scripts/new.py" }),
  ).toHaveValue("");
  await user.click(screen.getByRole("button", { name: "删除文件" }));
  await user.click(screen.getByRole("button", { name: "取消" }));
  expect(
    screen.getByRole("textbox", { name: "文件内容 scripts/new.py" }),
  ).toBeVisible();
  await user.click(screen.getByRole("button", { name: "删除文件" }));
  await user.click(screen.getByRole("button", { name: "删除文件" }));
  expect(screen.queryByRole("button", { name: "scripts/new.py" })).toBeNull();
  expect(changes.mock.calls.at(-1)?.[0].files).toHaveLength(2);
});

it("只读可看脚本但没有文件写动作", async () => {
  const user = userEvent.setup();
  const change = vi.fn();
  render(
    <SkillPackageWorkspace
      value={initial}
      documentKey="fixed:r1"
      readOnly
      onChange={change}
    />,
  );
  expect(screen.queryByRole("button", { name: "新建文件" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "scripts/main.py" }));
  expect(
    screen.getByRole("textbox", { name: "文件内容 scripts/main.py" }),
  ).toHaveAttribute("readonly");
  expect(screen.queryByRole("button", { name: "删除文件" })).toBeNull();
  expect(change).not.toHaveBeenCalled();
});

it("只读指南的相对链接阻止浏览器导航并切换固定包文件，缺失引用保留当前正文", async () => {
  const change = vi.fn();
  render(
    <SkillPackageWorkspace
      value={{
        ...initial,
        files: [
          {
            path: "references/fields.md",
            content: "# 字段说明\n[缺失](missing.md)\n[返回入口](../SKILL.md)",
          },
        ],
      }}
      documentKey="fixed-guide:r1"
      readOnly
      onChange={change}
    />,
  );
  expect(fireEvent.click(screen.getByRole("link", { name: "字段" }))).toBe(
    false,
  );
  expect(screen.getByRole("heading", { name: "字段说明" })).toBeVisible();
  expect(fireEvent.click(screen.getByRole("link", { name: "缺失" }))).toBe(
    false,
  );
  expect(
    screen.getByText("引用文件不存在或路径超出当前技能包，请检查链接。"),
  ).toBeVisible();
  expect(screen.getByRole("heading", { name: "字段说明" })).toBeVisible();
  expect(fireEvent.click(screen.getByRole("link", { name: "返回入口" }))).toBe(
    false,
  );
  expect(screen.getByRole("heading", { name: "入口" })).toBeVisible();
  expect(change).not.toHaveBeenCalled();
});
