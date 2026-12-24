import {
  installCodeEditorMeasurements,
  readCodeEditorText,
} from "../../test-support/codeEditor";
/** 资源历史读取元数据页，指定版本正文单独查询；错误不回退latest。 */
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup,
  screen,
  within,
  waitFor } from "@testing-library/react";
import { renderWithDiagnostics as render } from "@/test-support/diagnostics";
import userEvent from "@testing-library/user-event";
import { ResourceHistory } from "./ResourceHistory";

installCodeEditorMeasurements();
const paths: string[] = [];
let mismatched = false;
beforeEach(() => {
  paths.length = 0;
  mismatched = false;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      paths.push(String(input));
      const url = new URL(String(input), "http://localhost");
      if (url.pathname.endsWith("/version-options")) {
        const offset = Number(url.searchParams.get("offset"));
        return Response.json({
          items: [
            {
              revision: 125 - offset,
              digest: "fixed-digest",
              created_at: "2026-10-26T00:00:00",
            },
          ],
          total: 125,
        });
      }
      return Response.json({
        asset_id: "skill-a",
        revision: mismatched ? 125 : 25,
        digest: "fixed-old-content",
        created_at: "2026-10-23T00:00:00",
        config: {
          name: "历史名称",
          description: "历史说明",
          enabled: false,
          extension: { preserved: true },
          content: "<script>历史正文</script>\n保留原文",
        },
      });
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("读取第101条以后的版本，正文仅在选择后请求且按文本呈现", async () => {
  const user = userEvent.setup();
  render(<ResourceHistory kind="skills" assetId="skill-a" name="样例Skill" />);
  await screen.findByRole("button", { name: "查看修订 125" });
  for (const revision of [100, 75, 50, 25]) {
    await user.click(screen.getByRole("button", { name: "下一页" }));
    await screen.findByRole("button", { name: `查看修订 ${revision}` });
  }
  expect(paths).toHaveLength(5);
  expect(paths[4]).toBe(
    "/admin/platform/skills/skill-a/version-options?offset=100&limit=25",
  );
  await user.click(screen.getByRole("button", { name: "查看修订 25" }));
  const content = screen.getByRole("region", { name: "修订 25 内容" });
  await within(content).findByRole("tab", { name: "原文" });
  await user.click(within(content).getByRole("tab", { name: "原文" }));
  await waitFor(() =>
    expect(readCodeEditorText("Skill 正文（Markdown）")).toContain(
      "<script>历史正文</script>",
    ),
  );
  expect(content.querySelector("script")).toBeNull();
  await user.click(within(content).getByText("查看修订 25 原始配置"));
  const rawConfig = within(content).getByRole("region", {
    name: "查看修订 25 原始配置",
  });
  const tree = within(rawConfig).getByRole("group", { name: "JSON 数据" });
  expect(within(tree).getByText(/历史说明/)).toBeVisible();
  expect(within(tree).getByText(/^"?enabled"?$/)).toBeInTheDocument();
  expect(within(tree).getByText("false")).toBeInTheDocument();
  await user.click(
    within(tree).getByRole("button", { name: "展开 extension" }),
  );
  expect(within(tree).getByText(/^"?preserved"?$/)).toBeInTheDocument();
  expect(within(tree).getByText("true")).toBeInTheDocument();
  await user.click(within(rawConfig).getByRole("button", { name: "原文视图" }));
  expect(rawConfig).toHaveTextContent(/"description"\s*:\s*"历史说明"/);
  expect(rawConfig).toHaveTextContent(/"enabled"\s*:\s*false/);
  expect(rawConfig).toHaveTextContent(
    /"extension"\s*:\s*\{\s*"preserved"\s*:\s*true/,
  );
  expect(paths.at(-1)).toBe("/admin/platform/skills/skill-a/versions/25");
  expect(paths.some((path) => path.endsWith("/versions"))).toBe(false);
});

it("返回了别的修订时提示契约错误，不展示错误版本内容", async () => {
  mismatched = true;
  const user = userEvent.setup();
  render(<ResourceHistory kind="skills" assetId="skill-a" name="样例Skill" />);
  await screen.findByRole("button", { name: "查看修订 125" });
  for (const revision of [100, 75, 50, 25]) {
    await user.click(screen.getByRole("button", { name: "下一页" }));
    await screen.findByRole("button", { name: `查看修订 ${revision}` });
  }
  await user.click(screen.getByRole("button", { name: "查看修订 25" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "服务端响应与接口契约不一致",
  );
  expect(
    screen.queryByText(/<script>历史正文<\/script>/),
  ).not.toBeInTheDocument();
});
