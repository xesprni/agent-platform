import {
  installCodeEditorMeasurements,
  replaceCodeEditorText,
  readCodeEditorText,
} from "../../test-support/codeEditor";
/** 子表单经Portal提交不能触发资源表单校验、保存或改变文件选择。 */
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ResourceForm } from "./ResourceForm";

installCodeEditorMeasurements();
afterEach(cleanup);

it("入口为空时新建脚本仍保留脚本选择，零资源保存", async () => {
  const user = userEvent.setup();
  const save = vi.fn();
  render(
    <ResourceForm
      kind="skills"
      pending={false}
      editable
      onSave={save}
      onCancel={vi.fn()}
    />,
  );
  await user.click(screen.getAllByRole("button", { name: "新建文件" })[0]);
  await user.type(screen.getByLabelText("文件路径"), "scripts/summary.py");
  await user.click(screen.getByRole("button", { name: "创建文件" }));
  expect(
    await screen.findByLabelText("文件内容 scripts/summary.py"),
  ).toBeVisible();
  expect(
    screen.getByRole("button", { name: /scripts\/summary.py/ }),
  ).toHaveAttribute("aria-current", "page");
  expect(screen.queryByText("请填写技能入口正文。")).toBeNull();
  expect(save).not.toHaveBeenCalled();
});

it("Skill 草稿切换到实际安全 Markdown 预览再回编辑不丢稿，预览时保存同一正文", async () => {
  const save = vi.fn().mockResolvedValue(undefined);
  const user = userEvent.setup();
  render(
    <ResourceForm
      kind="skills"
      pending={false}
      editable
      onSave={save}
      onCancel={vi.fn()}
    />,
  );
  await user.type(screen.getByLabelText("名称"), "预览样例");
  const content =
    '# 草稿标题\n\n| 列名 |\n| --- |\n| 内容 |\n\n[危险链接](javascript:alert(1))\n\n<img src="https://example.invalid/track.png">';
  await replaceCodeEditorText("Skill 正文（Markdown）", content);
  await user.click(screen.getByRole("tab", { name: "预览" }));
  expect(screen.getByRole("heading", { name: "草稿标题" })).toBeVisible();
  expect(screen.getByRole("table")).toHaveTextContent("列名");
  expect(document.querySelector('a[href^="javascript:"]')).toBeNull();
  expect(document.querySelector("img")).toBeNull();
  await user.click(screen.getByRole("tab", { name: "编辑正文" }));
  expect(readCodeEditorText("Skill 正文（Markdown）")).toBe(content);
  await user.click(screen.getByRole("tab", { name: "预览" }));
  await user.click(screen.getByRole("button", { name: "新建技能" }));
  expect(save).toHaveBeenCalledExactlyOnceWith(
    expect.objectContaining({ skillPackage: { content, files: [] } }),
  );
});
