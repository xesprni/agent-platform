/** 分支提交失败仍显示无值诊断及精确配置修订；旧记录兼容缺少输入证据。 */
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { MessageRecords } from "./MessageEvidence";
const attempt = {
  id: "attempt-one",
  attempt: 1,
  status: "REJECTED",
  error_code: "KAFKA_INPUT_SCHEMA_INVALID",
  actor_id: "service-one",
  created_at: "2026-11-02T10:00:00Z",
};
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it("未创建运行的拒绝分支显示来源路径、目标字段、Schema 路径和版本", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({
        items: [
          {
            ...attempt,
            input_evidence: {
              schema_version: 1,
              policy_version: 3,
              bundle_digest: "bundle-digest",
              trigger_revision: 2,
              trigger_schema_digest: "schema-digest",
              mapping_digest: "mapping-digest",
              diagnostics: [
                {
                  code: "KAFKA_MAPPING_PATH_MISSING",
                  source_pointer: "/order/amount",
                  target_field: "amount",
                  schema_path: "/properties/amount",
                },
              ],
            },
          },
        ],
        total: 1,
      }),
    ),
  );
  render(
    <MemoryRouter>
      <MessageRecords
        messageId="message-one"
        routeId="route-one"
        section="attempts"
        source="/messages/message-one"
      />
    </MemoryRouter>,
  );
  expect(await screen.findByText(/来源 \/order\/amount/)).toHaveTextContent(
    "目标 amount",
  );
  expect(screen.getByText(/触发器 r2/)).toHaveTextContent("策略 v3");
  expect(screen.getByText("未产生运行")).toBeInTheDocument();
});
it("历史提交没有输入证据时仍可阅读", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => Response.json({ items: [attempt], total: 1 })),
  );
  render(
    <MemoryRouter>
      <MessageRecords
        messageId="message-one"
        routeId="route-one"
        section="attempts"
        source="/messages/message-one"
      />
    </MemoryRouter>,
  );
  await screen.findByText("第 1 次提交");
  expect(
    screen.queryByRole("button", { name: "消息输入校验证据" }),
  ).not.toBeInTheDocument();
});
