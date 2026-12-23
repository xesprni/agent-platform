/** 流式与最终阅读必须对跨段结构给出相同的安全 DOM。 */
import { cleanup, render } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { MarkdownPreview } from "./MarkdownPreview";
afterEach(cleanup);
it.each([
  "开头\n\n结尾",
  "~~~js\na\n\nb\n~~~\n\n尾",
  "- 甲\n\n- 乙",
  "> 引文\n>\n> 继续",
  "查看[引用]\n\n[引用]: https://example.org",
])("流式保留跨段结构 %s", (text) => {
  const { container, rerender } = render(
    <MarkdownPreview streaming text={text} />,
  );
  const structure = container
    .querySelector(".markdown-preview")
    ?.innerHTML.replace(/>\n</g, "><");
  rerender(<MarkdownPreview text={text} />);
  expect(
    container
      .querySelector(".markdown-preview")
      ?.innerHTML.replace(/>\n</g, "><"),
  ).toBe(structure);
});
