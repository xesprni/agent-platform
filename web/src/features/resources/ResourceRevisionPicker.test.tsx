/** 显式修订选择保留离页绑定；取消后的迟到响应不可覆盖新页或新正文。 */
import { act, cleanup, render, screen } from "@testing-library/react";
import { renderWithDiagnostics } from "../../test-support/diagnostics";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { ResourceRevisionContent } from "./ResourceHistory";
import { ResourceRevisionPicker } from "./ResourceRevisionPicker";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function deferredResponse() {
  let resolve: (value: Response) => void = () => undefined;
  const promise = new Promise<Response>((complete) => {
    resolve = complete;
  });
  return { promise, resolve };
}
function version(revision: number) {
  return {
    revision,
    digest: `digest-${revision}`,
    created_at: "2026-10-26T00:00:00Z",
  };
}

it("固定旧修订在第101条之后仍保留，翻页不调用更换绑定", async () => {
  const changed = vi.fn();
  const paths: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      paths.push(String(input));
      const offset = Number(
        new URL(String(input), "http://localhost").searchParams.get("offset"),
      );
      return Response.json({ items: [version(125 - offset)], total: 125 });
    }),
  );
  const user = userEvent.setup();
  renderWithDiagnostics(
    <ResourceRevisionPicker
      kind="skills"
      assetId="skill-a"
      revision={1}
      label="固定修订"
      onChange={changed}
    />,
  );
  await screen.findByRole("button", { name: "下一页" });
  await user.click(screen.getByRole("combobox", { name: "固定修订" }));
  await screen.findByRole("option", { name: "r125 · digest-125" });
  await user.keyboard("{Escape}");
  for (const revision of [100, 75, 50, 25]) {
    await user.click(screen.getByRole("button", { name: "下一页" }));
    await user.click(screen.getByRole("combobox", { name: "固定修订" }));
    await screen.findByRole("option", {
      name: `r${revision} · digest-${revision}`,
    });
    await user.keyboard("{Escape}");
    expect(
      screen.getByRole("combobox", { name: "固定修订" }),
    ).toHaveTextContent("r1（当前选择，未在本页）");
  }
  expect(paths.at(-1)).toContain("offset=100&limit=25");
  expect(changed).not.toHaveBeenCalled();
  await user.click(screen.getByRole("combobox", { name: "固定修订" }));
  await user.click(screen.getByRole("option", { name: "r25 · digest-25" }));
  expect(changed).toHaveBeenCalledExactlyOnceWith(25);
});

it("切换固定正文中止旧请求，即使传输迟到也只显示新修订", async () => {
  const older = deferredResponse();
  let oldSignal: AbortSignal | undefined;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, options: RequestInit) => {
      if (String(input).endsWith("/1")) {
        oldSignal = options.signal ?? undefined;
        return older.promise;
      }
      return Response.json({
        ...version(2),
        asset_id: "skill-a",
        config: { content: "新选择的固定正文" },
      });
    }),
  );
  const view = render(
    <ResourceRevisionContent kind="skills" assetId="skill-a" revision={1} />,
  );
  view.rerender(
    <ResourceRevisionContent kind="skills" assetId="skill-a" revision={2} />,
  );
  await screen.findByText("新选择的固定正文");
  expect(oldSignal?.aborted).toBe(true);
  await act(async () =>
    older.resolve(
      Response.json({
        ...version(1),
        asset_id: "skill-a",
        config: { content: "迟到的旧正文" },
      }),
    ),
  );
  expect(screen.queryByText("迟到的旧正文")).not.toBeInTheDocument();
  expect(screen.getByText("新选择的固定正文")).toBeInTheDocument();
});

it("固定版本不可用时保持错误，重试仍请求同版本而非当前资源", async () => {
  const paths: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      paths.push(String(input));
      if (paths.length === 1)
        return Response.json(
          {
            error: {
              code: "ASSET_REVISION_NOT_FOUND",
              message: "资产版本不存在",
            },
          },
          { status: 404 },
        );
      return Response.json({
        ...version(1),
        asset_id: "skill-a",
        config: { content: "固定r1正文" },
      });
    }),
  );
  const user = userEvent.setup();
  render(
    <ResourceRevisionContent kind="skills" assetId="skill-a" revision={1} />,
  );
  expect(await screen.findByRole("alert")).toHaveTextContent("资产版本不存在");
  await user.click(screen.getByRole("button", { name: "重试" }));
  await screen.findByText("固定r1正文");
  expect(paths).toEqual([
    "/admin/platform/skills/skill-a/versions/1",
    "/admin/platform/skills/skill-a/versions/1",
  ]);
});

it("普通模式按修订号选择，不展示摘要", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => Response.json({ items: [version(7)], total: 1 })),
  );
  const user = userEvent.setup();
  const changed = vi.fn();
  render(
    <ResourceRevisionPicker
      kind="skills"
      assetId="skill-a"
      revision={1}
      label="固定修订"
      onChange={changed}
    />,
  );
  await user.click(screen.getByRole("combobox", { name: "固定修订" }));
  const option = await screen.findByRole("option", { name: "r7" });
  expect(document.body).not.toHaveTextContent("digest-7");
  await user.click(option);
  expect(changed).toHaveBeenCalledExactlyOnceWith(7);
});
