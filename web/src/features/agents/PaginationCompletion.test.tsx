/** 分页验证实际数据窗口、独立选择器及固定绑定，避免只检验控件外观。 */
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { chooseSelect, readSelectedValue } from "../../test-support/select";
import { AgentModelFields } from "./AgentModelFields";
import { DatabaseReceiptResult } from "./DatabaseReceiptResult";
import { defaultConfig } from "./types";
import { databaseApi } from "./databaseApi";
import { databaseReceiptApi } from "./databaseReceiptApi";
import { agentManagementApi } from "./managementApi";
import { assetVersionsApi } from "../resources/versions";
import { ResourceRevisionPicker } from "../resources/ResourceRevisionPicker";
import { ReportEvidenceList } from "../history/ReportEvidenceList";
import type { ReportEvidence } from "../history/types";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("四类公开分页helper按容量计算真实limit和offset", async () => {
  const paths: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      paths.push(input);
      return Response.json({ items: [], total: 0 });
    }),
  );
  const signal = new AbortController().signal;
  await assetVersionsApi.options({
    kind: "skills",
    assetId: "skill",
    page: 2,
    pageSize: 10,
    signal,
  });
  await databaseApi.list({ page: 1, pageSize: 50 }, signal);
  await databaseApi.revisions(
    { connectionId: "db", page: 2, pageSize: 10 },
    signal,
  );
  await databaseReceiptApi.list(
    { runId: "run", page: 1, pageSize: 100 },
    signal,
  );
  await agentManagementApi.history(
    { profileId: "agent", page: 3, pageSize: 10, status: "", revision: "" },
    signal,
  );
  expect(paths).toEqual([
    "/admin/riskcenter/skills/skill/version-options?offset=20&limit=10",
    "/admin/riskcenter/agent-resources/database?offset=50&limit=50",
    "/admin/riskcenter/connections/db/revisions?offset=20&limit=10",
    "/admin/riskcenter/database-executions?run_id=run&offset=100&limit=100",
    "/admin/riskcenter/agents/agent/runs?offset=30&limit=10",
  ]);
});

it("数据库回执本地切片随容量变化回到第一页且不会重新执行SQL", async () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  render(
    <DatabaseReceiptResult
      result={{
        execution_id: "receipt",
        result_kind: "rows",
        completion_state: "completed",
        connection_revision: 1,
        captured_at: "2026-10-27T00:00:00Z",
        evidence_ref: "receipt",
        columns: [{ name: "编号", type: "STRING" }],
        rows: Array.from({ length: 36 }, (_, index) => ({
          编号: `记录-${index + 1}`,
        })),
      }}
    />,
  );
  const table = screen.getByRole("table", { name: "数据库返回行" });
  expect(within(table).getAllByRole("row")).toHaveLength(26);
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  expect(within(table).getByText('"记录-26"')).toBeInTheDocument();
  await chooseSelect("每页条数", "10 条/页");
  expect(within(table).getAllByRole("row")).toHaveLength(11);
  expect(within(table).getByText('"记录-1"')).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "上一页" })).toBeDisabled();
  await chooseSelect("每页条数", "50 条/页");
  expect(within(table).getAllByRole("row")).toHaveLength(37);
  expect(fetch).not.toHaveBeenCalled();
});

it("报告证据保留原10条默认窗口，切换容量后切片与页码一致", async () => {
  const version = {
    policy_version: 1,
    candidate_change_id: null,
    candidate_revision: null,
    bundle_digest: "digest",
  };
  const evidence: ReportEvidence[] = Array.from({ length: 32 }, (_, index) => ({
    source_run_id: `source-${index + 1}`,
    replay_run_id: `replay-${index + 1}`,
    baseline: version,
    replay_version: version,
    source_status: "SUCCEEDED",
    replay_status: "SUCCEEDED",
    source_elapsed_ms: 1,
    replay_elapsed_ms: 1,
    result_changed: false,
    decision_changed: false,
    excluded_reason: null,
    source_snapshot_keys: [],
    replay_snapshot_keys: [],
    snapshot_keys_truncated: false,
  }));
  render(
    <MemoryRouter>
      <ReportEvidenceList evidence={evidence} decision />
    </MemoryRouter>,
  );
  const table = screen.getByRole("table", { name: "报告样本证据" });
  expect(within(table).getAllByRole("row")).toHaveLength(11);
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  expect(
    within(table).getByRole("link", { name: "source-11" }),
  ).toBeInTheDocument();
  await chooseSelect("每页条数", "25 条/页");
  expect(within(table).getAllByRole("row")).toHaveLength(26);
  expect(
    within(table).getByRole("link", { name: "source-1" }),
  ).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "上一页" })).toBeDisabled();
});

it("模型连接和模型目录容量独立，改变容量不修改当前模型或其他草稿", async () => {
  const requests: URL[] = [];
  const config = defaultConfig();
  config.model.connection_id = "connection";
  config.model.model_id = "fixed-model";
  const changed = vi.fn();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      const url = new URL(input, "http://localhost");
      requests.push(url);
      if (url.pathname.endsWith("/catalog"))
        return Response.json({
          items: [
            {
              model_id: "fixed-model",
              capabilities: {
                streaming: true,
                structured_output: false,
                temperature: true,
                top_p: true,
              },
              capability_source: "model",
            },
          ],
          total: 120,
          revision: 1,
          provider: "custom",
          base_url: "https://model.invalid",
        });
      return Response.json({
        items: [{ id: "connection", name: "固定模型连接", enabled: true }],
        total: 120,
      });
    }),
  );
  render(<AgentModelFields config={config} onChange={changed} />);
  await screen.findAllByRole("combobox", { name: "每页条数" });
  const sizes = () => screen.getAllByRole("combobox", { name: "每页条数" });
  fireEvent.click(screen.getAllByRole("button", { name: "下一页" })[0]);
  await waitFor(() =>
    expect(requests.at(-1)?.searchParams.get("offset")).toBe("25"),
  );
  await chooseSelect(sizes()[0], "10 条/页");
  await waitFor(() =>
    expect(requests.at(-1)?.searchParams.get("limit")).toBe("10"),
  );
  expect(requests.at(-1)?.searchParams.get("offset")).toBe("0");
  expect(readSelectedValue(sizes()[1])).toBe("25");
  await chooseSelect(sizes()[1], "50 条/页");
  await waitFor(() => expect(requests.at(-1)?.pathname).toContain("/catalog"));
  expect(requests.at(-1)?.searchParams.get("limit")).toBe("50");
  expect(readSelectedValue(sizes()[0])).toBe("10");
  expect(readSelectedValue("模型连接")).toBe("connection");
  expect(readSelectedValue("模型")).toBe("fixed-model");
  expect(changed).not.toHaveBeenCalled();
});

it("固定修订在容量变化后仍保留，缩容再扩容控件始终可达", async () => {
  const paths: URL[] = [];
  const changed = vi.fn();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      paths.push(new URL(input, "http://localhost"));
      return Response.json({
        items: [{ revision: 30, digest: "d30", created_at: "2026-10-27" }],
        total: 30,
      });
    }),
  );
  render(
    <ResourceRevisionPicker
      kind="skills"
      assetId="s"
      revision={1}
      label="固定修订"
      onChange={changed}
    />,
  );
  await screen.findByRole("combobox", { name: "每页条数" });
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await waitFor(() =>
    expect(paths.at(-1)?.searchParams.get("offset")).toBe("25"),
  );
  await chooseSelect("每页条数", "10 条/页");
  await waitFor(() =>
    expect(paths.at(-1)?.searchParams.get("limit")).toBe("10"),
  );
  expect(paths.at(-1)?.searchParams.get("offset")).toBe("0");
  expect(readSelectedValue("固定修订")).toBe("1");
  await chooseSelect("每页条数", "100 条/页");
  await waitFor(() =>
    expect(paths.at(-1)?.searchParams.get("limit")).toBe("100"),
  );
  expect(
    screen.getByRole("combobox", { name: "每页条数" }),
  ).toBeInTheDocument();
  expect(changed).not.toHaveBeenCalled();
});

it("选择器第二页返回收缩总量时仍能回上一页，不丢失已选模型", async () => {
  const changed = vi.fn();
  const paths: URL[] = [];
  const config = defaultConfig();
  config.model.connection_id = "fixed";
  config.model.model_id = "fixed-model";
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      const url = new URL(input, "http://localhost");
      paths.push(url);
      if (url.pathname.endsWith("/catalog"))
        return Response.json({
          items: [],
          total: 0,
          revision: 1,
          provider: "custom",
          base_url: "https://model.invalid",
        });
      const away = Number(url.searchParams.get("offset")) > 0;
      return Response.json({
        items: away ? [] : [{ id: "fixed", name: "固定连接", enabled: true }],
        total: away ? 20 : 26,
      });
    }),
  );
  render(<AgentModelFields config={config} onChange={changed} />);
  fireEvent.click(await screen.findByRole("button", { name: "下一页" }));
  await waitFor(() =>
    expect(paths.at(-1)?.searchParams.get("offset")).toBe("25"),
  );
  const previous = await screen.findByRole("button", { name: "上一页" });
  await waitFor(() => expect(previous).toBeEnabled());
  expect(screen.getByText("共 20 条", { exact: false })).toBeInTheDocument();
  fireEvent.click(previous);
  await waitFor(() =>
    expect(paths.at(-1)?.searchParams.get("offset")).toBe("0"),
  );
  expect(readSelectedValue("模型连接")).toBe("fixed");
  expect(readSelectedValue("模型")).toBe("fixed-model");
  expect(changed).not.toHaveBeenCalled();
});
