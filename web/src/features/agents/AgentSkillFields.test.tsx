import { chooseSelect, findSelectOption } from "../../test-support/select";
/** 最新协议资源选择/排序保持固定版本；预览无写入，比较正文不执行HTML。 */
import { useState } from "react";
import { renderWithDiagnostics } from "../../test-support/diagnostics";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AgentSkillFields } from "./AgentSkillFields";
import { defaultConfig, type AgentConfig } from "./types";
import { skillContentDiff } from "./skillDiff";

const requests: string[] = [];
const changed = vi.fn();
function Harness({ skills = [] }: { skills?: AgentConfig["skills"] }) {
  const [config, setConfig] = useState<AgentConfig>(() => ({
    ...defaultConfig(),
    skills,
  }));
  return (
    <AgentSkillFields
      config={config}
      onChange={(next) => {
        changed(next);
        setConfig(next);
      }}
    />
  );
}
beforeEach(() => {
  requests.length = 0;
  changed.mockClear();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      requests.push(String(input));
      const path = new URL(String(input), "http://localhost").pathname;
      if (path.endsWith("/version-options"))
        return Response.json({
          items: [3, 2, 1].map((revision) => ({
            revision,
            digest: `digest${revision}`,
            created_at: "2026-10-26T00:00:00",
          })),
          total: 3,
        });
      if (path.includes("/versions/")) {
        const revision = Number(path.split("/").at(-1));
        return Response.json({
          asset_id: "skill-a",
          revision,
          digest: `digest${revision}`,
          created_at: "2026-10-26T00:00:00",
          config: {
            content: revision === 3 ? "固定正文\n新规则" : "固定正文\n旧规则",
          },
        });
      }
      return Response.json({
        items: [
          { id: "skill-a", name: "规则分析", revision: 3, enabled: true },
          { id: "skill-b", name: "数据审阅", revision: 2, enabled: true },
          {
            id: "skill-disabled",
            name: "停用资源",
            revision: 1,
            enabled: false,
          },
        ],
        total: 3,
      });
    }),
  );
});

it("离页绑定展示资源名称和当前停用，仍保留原固定修订与绑定启用", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      requests.push(String(input));
      if (String(input).includes("metadata_only=true"))
        return Response.json({
          id: "off-page",
          name: "离页已停用方法",
          description: "",
          revision: 9,
          enabled: false,
        });
      return Response.json({ items: [], total: 0 });
    }),
  );
  render(
    <MemoryRouter>
      <Harness
        skills={[{ skill_id: "off-page", revision: 1, enabled: true }]}
      />
    </MemoryRouter>,
  );
  await screen.findByRole("heading", { name: "离页已停用方法" });
  expect(screen.getByRole("status")).toHaveTextContent("当前资源已停用");
  expect(screen.getByText("固定修订 r1")).toBeInTheDocument();
  expect(screen.getByRole("switch", { name: "启用 Skill 1" })).toBeChecked();
  expect(changed).not.toHaveBeenCalled();
  expect(requests).toEqual([
    "/admin/platform/skills?offset=0&limit=25",
    "/admin/platform/skills/off-page?metadata_only=true",
  ]);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it("选择资源固定版本、禁止重复/停用，排序和启停保持旧协议", async () => {
  const user = userEvent.setup();
  render(
    <MemoryRouter>
      <Harness />
    </MemoryRouter>,
  );
  await findSelectOption("选择已登记 Skill", "规则分析 · r3");
  expect(
    screen.getByRole("option", { name: "停用资源 · r1（停用）" }),
  ).toHaveAttribute("aria-disabled", "true");
  await chooseSelect(
    screen.getByLabelText("选择已登记 Skill"),
    "规则分析 · r3",
  );
  await user.click(screen.getByRole("button", { name: "添加 Skill" }));
  expect(
    await findSelectOption("选择已登记 Skill", "规则分析 · r3"),
  ).toHaveAttribute("aria-disabled", "true");
  await chooseSelect(
    screen.getByLabelText("选择已登记 Skill"),
    "数据审阅 · r2",
  );
  await user.click(screen.getByRole("button", { name: "添加 Skill" }));
  // 未展开版本/正文时只读取一次资源目录，不按每条绑定发请求。
  expect(requests).toHaveLength(1);
  await user.click(screen.getByRole("button", { name: "上移 Skill 2" }));
  expect(
    within(screen.getByRole("region", { name: "Skill 1" })).getByText(
      "skill-b",
    ),
  ).toBeInTheDocument();
  await user.click(screen.getByRole("switch", { name: "启用 Skill 1" }));
  expect(changed).toHaveBeenLastCalledWith(
    expect.objectContaining({
      schema_version: 4,
      skills: [
        { skill_id: "skill-b", revision: 2, enabled: false },
        { skill_id: "skill-a", revision: 3, enabled: true },
      ],
    }),
  );
});
it("固定正文、双修订比较与显式更换使用各自选择，不暗改绑定", async () => {
  const user = userEvent.setup();
  renderWithDiagnostics(
    <MemoryRouter>
      <Harness />
    </MemoryRouter>,
  );
  await findSelectOption("选择已登记 Skill", "规则分析 · r3");
  await chooseSelect(
    screen.getByLabelText("选择已登记 Skill"),
    "规则分析 · r3",
  );
  await user.click(screen.getByRole("button", { name: "添加 Skill" }));
  await user.click(screen.getByRole("button", { name: "查看固定正文与差异" }));
  expect(await screen.findByText(/固定正文\s+新规则/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "比较其他修订" }));
  await findSelectOption("比较目标修订", "r1 · digest1");
  await chooseSelect("比较目标修订", "r1 · digest1");
  expect(await screen.findByText(/- 新规则\s+\+ 旧规则/)).toBeInTheDocument();
  expect(changed).toHaveBeenCalledTimes(1);
  await user.click(screen.getByRole("button", { name: "更换修订" }));
  await chooseSelect("Skill 1 固定修订", "r2 · digest2");
  expect(changed).toHaveBeenLastCalledWith(
    expect.objectContaining({
      skills: [{ skill_id: "skill-a", revision: 2, enabled: true }],
    }),
  );
  expect(
    screen.queryByRole("region", { name: "Skill修订差异" }),
  ).not.toBeInTheDocument();
});

it("键盘排序保留当前Skill的焦点、展开正文和已读取证据", async () => {
  const user = userEvent.setup();
  render(
    <MemoryRouter>
      <Harness />
    </MemoryRouter>,
  );
  await findSelectOption("选择已登记 Skill", "规则分析 · r3");
  for (const id of ["skill-a", "skill-b"]) {
    await chooseSelect(
      screen.getByLabelText("选择已登记 Skill"),
      id === "skill-a" ? "规则分析 · r3" : "数据审阅 · r2",
    );
    await user.click(screen.getByRole("button", { name: "添加 Skill" }));
  }
  const first = screen.getByRole("region", { name: "Skill 1" });
  await user.click(
    within(first).getByRole("button", { name: "查看固定正文与差异" }),
  );
  await within(first).findByText(/固定正文\s+新规则/);
  const count = requests.length;
  const move = within(first).getByRole("button", { name: "下移 Skill 1" });
  move.focus();
  await user.keyboard("{Enter}");
  const moved = screen.getByRole("region", { name: "Skill 2" });
  expect(within(moved).getByText("skill-a")).toBeInTheDocument();
  expect(
    within(moved).getByRole("button", { name: "上移 Skill 2" }),
  ).toHaveFocus();
  expect(within(moved).getByText(/固定正文\s+新规则/)).toBeInTheDocument();
  expect(
    within(moved).getByRole("button", { name: "收起正文" }),
  ).toHaveAttribute("aria-expanded", "true");
  expect(requests).toHaveLength(count);
});

it("差异明确共同上下文、空行和相同正文，长正文不采用平方级矩阵", () => {
  expect(
    skillContentDiff({ before: "开头\n旧\n结尾", after: "开头\n新\n结尾" }),
  ).toBe("共同前文 1 行；共同后文 1 行。\n- 旧\n+ 新");
  expect(skillContentDiff({ before: "相同", after: "相同" })).toBe(
    "正文一致。",
  );
  expect(skillContentDiff({ before: "", after: "新增\n" })).toContain("+ 新增");
  const prefix = "行\n".repeat(20000);
  expect(
    skillContentDiff({ before: prefix + "旧", after: prefix + "新" }),
  ).toContain("共同前文 20000 行");
});
