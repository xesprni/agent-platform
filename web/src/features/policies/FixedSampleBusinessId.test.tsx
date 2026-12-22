/** 固定样例编号属于定义的一部分，模拟请求不能临时换成另一笔业务。 */
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { ChangeChecks } from "./ChangeChecks";
import {
  CheckRequirementsForm,
  defaultCheckRequirements,
} from "./CheckRequirementsForm";
import { emptyBundle, policyApi } from "./api";
import type { Change } from "../../api/contracts";

vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({ can: () => true }),
}));
const change: Change = {
  id: "fixed-draft",
  policy_id: "fixed-policy",
  revision: 2,
  status: "DRAFT",
  base_version: 1,
  bundle: emptyBundle(),
};
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("固定样例使用定义内明确编号，输入和顶层请求保持同一业务 ID", async () => {
  const action = vi
    .spyOn(policyApi, "action")
    .mockResolvedValue({ run_id: "sample-run" });
  const inputs = { business_id: "SAMPLE-Order-0001", amount: 8 };
  render(
    <MemoryRouter>
      <ChangeChecks
        change={change}
        requirements={{
          ...defaultCheckRequirements(),
          fixed_samples: [{ id: "sample-1", inputs, expected_result: {} }],
        }}
        disabled={false}
        reload={vi.fn()}
      />
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByRole("button", { name: "补充 / 校验证据" }));
  fireEvent.click(screen.getByRole("button", { name: "固定样例 sample-1" }));
  expect(screen.getByText("SAMPLE-Order-0001")).toBeVisible();
  expect(screen.queryByLabelText("业务 ID")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "运行此固定样例" }));
  await waitFor(() =>
    expect(action).toHaveBeenCalledWith("fixed-draft", "simulate", {
      expected_revision: 2,
      business_id: "SAMPLE-Order-0001",
      inputs,
    }),
  );
});

it("历史固定样例缺编号时不生成不匹配的证据", () => {
  const action = vi.spyOn(policyApi, "action");
  render(
    <MemoryRouter>
      <ChangeChecks
        change={change}
        requirements={{
          ...defaultCheckRequirements(),
          fixed_samples: [
            { id: "old-sample", inputs: { amount: 8 }, expected_result: {} },
          ],
        }}
        disabled={false}
        reload={vi.fn()}
      />
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByRole("button", { name: "补充 / 校验证据" }));
  fireEvent.click(screen.getByRole("button", { name: "固定样例 old-sample" }));
  expect(screen.getByText(/请先更新样例定义再运行/)).toBeVisible();
  expect(screen.getByRole("button", { name: "运行此固定样例" })).toBeDisabled();
  expect(action).not.toHaveBeenCalled();
});

it("新固定样例缺业务 ID 时JSON应用拒绝并保留原文", async () => {
  const onChange = vi.fn();
  render(
    <CheckRequirementsForm
      value={defaultCheckRequirements()}
      onChange={onChange}
    />,
  );
  fireEvent.click(
    screen.getByRole("button", { name: "发布检查要求（创建后固定）" }),
  );
  const raw = JSON.stringify({
    samples: [{ id: "new-sample", inputs: { amount: 8 }, expected_result: {} }],
  });
  const editor = screen.getByLabelText(
    "固定样例（{samples:[{id,inputs,expected_result}]}）",
  );
  fireEvent.change(editor, { target: { value: raw } });
  fireEvent.click(screen.getByRole("button", { name: "应用本地配置" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "inputs 必须包含有效 business_id",
  );
  expect(editor).toHaveValue(raw);
  expect(onChange).not.toHaveBeenCalled();
});
