import {
  chooseSelect,
  findSelectOption,
  readSelectedValue,
} from "../../test-support/select";
/** 显式采用配置的版本筛选、CAS 请求和不可执行修订提示。 */
import { ApiDefaults } from "../../api/client";
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { ThreadProfileRevision } from "./ThreadProfileRevision";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
function setup(notice: string | null = null, busy = false) {
  const writes: unknown[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (_url: string, options?: RequestInit) => {
      if (options?.method === "POST") {
        writes.push(JSON.parse(String(options.body)));
        return Response.json({ id: "thread" });
      }
      return Response.json({
        items: [
          { revision: 3, published: false },
          { revision: 2, published: true, dependency_notice: notice },
          { revision: 1, published: true },
        ],
        total: 3,
      });
    }),
  );
  const onAdopt = vi.fn(async () => undefined);
  render(
    <ThreadProfileRevision
      threadId="thread"
      profileId="profile"
      current={1}
      busy={busy}
      canExecute
      onAdopt={onAdopt}
    />,
  );
  fireEvent.click(screen.getByText("会话配置：固定 r1"));
  return { writes, onAdopt };
}
async function select() {
  await findSelectOption("采用已发布修订", "r2");
  await chooseSelect(screen.getByLabelText("采用已发布修订"), /^r2(?: ·|（|$)/);
  fireEvent.change(screen.getByLabelText("采用原因"), {
    target: { value: "确认采用新配置" },
  });
}
it("只有曾发布修订可选，确认后携带当前绑定CAS和原因", async () => {
  const { writes, onAdopt } = setup();
  await select();
  await findSelectOption("采用已发布修订", "r2");
  expect(screen.queryByRole("option", { name: "r3" })).not.toBeInTheDocument();
  fireEvent.keyDown(screen.getByLabelText("采用已发布修订"), { key: "Escape" });
  fireEvent.click(screen.getByRole("button", { name: "采用所选配置" }));
  expect(writes).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: "确认采用" }));
  await waitFor(() => expect(onAdopt).toHaveBeenCalledTimes(1));
  expect(writes).toEqual([
    { expected_profile_revision: 1, revision: 2, reason: "确认采用新配置" },
  ]);
});
it("运行占用时禁止切换", async () => {
  const { writes } = setup(null, true);
  await select();
  expect(screen.getByRole("button", { name: "采用所选配置" })).toBeDisabled();
  expect(writes).toHaveLength(0);
});
it("采用已提交但刷新失败后锁定参数，取消确认再重试仍只读取", async () => {
  const { writes, onAdopt } = setup();
  onAdopt.mockRejectedValueOnce(new Error("读取失败"));
  await select();
  fireEvent.click(screen.getByRole("button", { name: "采用所选配置" }));
  fireEvent.click(screen.getByRole("button", { name: "确认采用" }));
  await screen.findByText(/操作已提交，但状态刷新失败/);
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  expect(screen.getByLabelText("采用已发布修订")).toBeDisabled();
  expect(screen.getByLabelText("采用原因")).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "重新读取会话配置" }));
  fireEvent.click(screen.getByRole("button", { name: "确认采用" }));
  await waitFor(() => expect(onAdopt).toHaveBeenCalledTimes(2));
  expect(writes).toHaveLength(1);
});
it("依赖无效的修订明确提示并禁止采用，不静默替换为最新", async () => {
  setup("固定依赖已停用，请选择可执行的已发布修订");
  await findSelectOption("采用已发布修订", "r2（需检查）");
  await chooseSelect(screen.getByLabelText("采用已发布修订"), /^r2(?: ·|（|$)/);
  expect(
    screen.getByText("固定依赖已停用，请选择可执行的已发布修订"),
  ).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "采用所选配置" })).toBeDisabled();
});

it("超过一百修订仍可按已发布分页选择，切页不丢待采用目标", async () => {
  const paths: string[] = [];
  const writes: unknown[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      paths.push(String(url));
      if (options?.method === "POST") {
        writes.push(JSON.parse(String(options.body)));
        return Response.json({ id: "thread" });
      }
      return Response.json({
        items: String(url).includes(`offset=${ApiDefaults.pageSize}`)
          ? [{ revision: 3, published: true }]
          : [{ revision: 114, published: true }],
        total: 39,
      });
    }),
  );
  const adopted = vi.fn(async () => undefined);
  render(
    <ThreadProfileRevision
      threadId="thread"
      profileId="profile"
      current={1}
      busy={false}
      canExecute
      onAdopt={adopted}
    />,
  );
  fireEvent.click(screen.getByText("会话配置：固定 r1"));
  await findSelectOption("采用已发布修订", "r114");
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await findSelectOption("采用已发布修订", "r3");
  await chooseSelect(screen.getByLabelText("采用已发布修订"), /^r3(?: ·|（|$)/);
  fireEvent.change(screen.getByLabelText("采用原因"), {
    target: { value: "恢复已发布的较早配置" },
  });
  fireEvent.click(screen.getByRole("button", { name: "上一页" }));
  await findSelectOption("采用已发布修订", "r114");
  expect(readSelectedValue(screen.getByLabelText("采用已发布修订"))).toBe("3");
  fireEvent.click(screen.getByRole("button", { name: "采用所选配置" }));
  fireEvent.click(screen.getByRole("button", { name: "确认采用" }));
  await waitFor(() => expect(adopted).toHaveBeenCalledOnce());
  expect(writes).toEqual([
    {
      expected_profile_revision: 1,
      revision: 3,
      reason: "恢复已发布的较早配置",
    },
  ]);
  expect(paths).toContain(
    `/admin/riskcenter/agents/profile/versions?published=true&offset=${ApiDefaults.pageSize}&limit=${ApiDefaults.pageSize}`,
  );
});
