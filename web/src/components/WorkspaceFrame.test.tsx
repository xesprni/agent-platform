/** 工作区容器只装配布局；导航改变不得替调用方重建草稿或阻断表单语义。 */
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SectionedTask, WorkspaceFrame } from "./WorkspaceFrame";

afterEach(cleanup);

it("头、导航、工具与尾部处在正文外，原生外置提交仍关联同一表单", async () => {
  const submit = vi.fn();
  render(
    <WorkspaceFrame
      label="连接工作区"
      header={<h1>连接配置</h1>}
      navigation={<button>地址与认证</button>}
      toolbar={<button>刷新</button>}
      footer={
        <button type="submit" form="configuration">
          保存
        </button>
      }
    >
      <form
        id="configuration"
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        <label>
          名称
          <input defaultValue="连接甲" />
        </label>
      </form>
    </WorkspaceFrame>,
  );
  const frame = screen.getByRole("region", { name: "连接工作区" });
  const content = screen
    .getByRole("textbox")
    .closest(".workspace-frame__content");
  expect(frame).toHaveAttribute("data-workspace-boundary", "true");
  expect(content).not.toContainElement(screen.getByRole("heading"));
  expect(content).not.toContainElement(
    screen.getByRole("button", { name: "地址与认证" }),
  );
  expect(content).not.toContainElement(screen.getByRole("contentinfo"));
  await userEvent.setup().click(screen.getByRole("button", { name: "保存" }));
  expect(submit).toHaveBeenCalledTimes(1);
});

it("受控章节栏更新保留同一输入实例和未保存内容，delegated显式交给内容滚动", async () => {
  const fields = (
    <label>
      草稿
      <input defaultValue="" />
    </label>
  );
  const { rerender } = render(
    <SectionedTask navigation={<button>基本信息</button>} scroll="delegated">
      {fields}
    </SectionedTask>,
  );
  const draft = screen.getByRole("textbox", { name: "草稿" });
  await userEvent.setup().type(draft, "尚未保存");
  rerender(
    <SectionedTask navigation={<button>运行限制</button>} scroll="delegated">
      {fields}
    </SectionedTask>,
  );
  expect(screen.getByRole("textbox", { name: "草稿" })).toBe(draft);
  expect(draft).toHaveValue("尚未保存");
  expect(draft.closest(".workspace-frame__content")).toHaveClass(
    "workspace-frame__content--delegated",
  );
});
