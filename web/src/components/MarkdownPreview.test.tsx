/** Markdown预览保留结构化阅读能力，不执行HTML或自动请求图片。 */
import { afterEach, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { MarkdownPreview } from "./ui";

afterEach(cleanup);

it("成熟GFM解析器支持标题、表格、任务与代码块，原始HTML不进入DOM", () => {
  const { container } = render(
    <MarkdownPreview
      text={
        '# 审核说明\n\n| 对象 | 状态 |\n| --- | --- |\n| 甲 | 完成 |\n\n- [x] 已审核\n\n```json\n{"safe": true}\n```\n\n<script>alert(1)</script>\n<div onclick="alert(1)">不可执行HTML</div>'
      }
    />,
  );
  expect(screen.getByRole("heading", { name: "审核说明" })).toBeVisible();
  expect(screen.getByRole("table")).toHaveTextContent("对象状态甲完成");
  expect(screen.getByRole("img", { name: "已完成" })).toBeVisible();
  expect(screen.getByText('"safe":')).toBeVisible();
  expect(container.querySelector("script,[onclick]")).toBeNull();
});

it("危险链接不可点击，外部链接隔离窗口，远程图片不挂载img", () => {
  const { container } = render(
    <MarkdownPreview
      text={
        '[危险](javascript:alert%281%29)\n\n[文档](https://example.com/docs "原生提示不使用")\n\n![证据](https://example.com/pixel.png)'
      }
    />,
  );
  expect(screen.getByText("危险").closest("a")).toBeNull();
  expect(screen.getByRole("link", { name: "文档" })).toHaveAttribute(
    "rel",
    "noopener noreferrer",
  );
  expect(screen.getByRole("link", { name: "文档" })).not.toHaveAttribute(
    "title",
  );
  expect(container.querySelector("img")).toBeNull();
  expect(screen.getByText("[图片：证据]")).toBeVisible();
});
