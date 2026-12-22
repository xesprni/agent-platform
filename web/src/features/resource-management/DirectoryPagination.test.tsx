/** 各主目录容量必须进入真实服务端查询，URL保留筛选、hash并原子归零。 */
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { chooseSelect } from "../../test-support/select";
import { PolicyList } from "../policies/PolicyList";
import { AgentsPage } from "../agents/AgentsPage";
import { ConnectionsPage } from "../connections/ConnectionsPage";
import { ResourcesPage } from "../resources/ResourcesPage";
import { RunsPage } from "../runs/RunsPage";
import { MessagesPage } from "../messages/MessagesPage";
import { DeliveriesPage } from "../deliveries/DeliveriesPage";
import { SchedulesPage } from "../schedules/SchedulesPage";

vi.mock("../auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "operator", tenant_id: "tenant", permissions: [] },
    can: () => true,
  }),
}));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it.each([
  {
    route: "policies",
    endpoint: "/admin/riskcenter/policies",
    element: <PolicyList />,
  },
  {
    route: "agents",
    endpoint: "/admin/riskcenter/agents",
    element: <AgentsPage />,
  },
  {
    route: "connections",
    endpoint: "/admin/riskcenter/connections",
    element: <ConnectionsPage />,
  },
  {
    route: "model-connections",
    endpoint: "/admin/riskcenter/model-connections",
    element: <ResourcesPage kind="model-connections" />,
  },
  {
    route: "mcp-connections",
    endpoint: "/admin/riskcenter/mcp-connections",
    element: <ResourcesPage kind="mcp-connections" />,
  },
  {
    route: "skills",
    endpoint: "/admin/riskcenter/skills",
    element: <ResourcesPage kind="skills" />,
  },
  { route: "runs", endpoint: "/admin/riskcenter/runs", element: <RunsPage /> },
  {
    route: "messages",
    endpoint: "/admin/riskcenter/kafka/messages",
    element: <MessagesPage />,
  },
  {
    route: "deliveries",
    endpoint: "/admin/riskcenter/deliveries",
    element: <DeliveriesPage />,
  },
  {
    route: "schedules",
    endpoint: "/admin/riskcenter/schedules",
    element: <SchedulesPage />,
  },
])(
  "$route 切换容量实际发送limit/offset并保留浏览上下文",
  async ({ route, endpoint, element }) => {
    const reads: URL[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: string) => {
        const url = new URL(input, "http://localhost");
        reads.push(url);
        if (url.pathname.endsWith("/statistics"))
          return Response.json({
            total_messages: 150,
            stored_bytes: 0,
            pending_messages: 0,
            rejected_messages: 0,
            unavailable_payloads: 0,
            oldest_pending_at: null,
          });
        return Response.json({ items: [], total: 150 });
      }),
    );
    const router = createMemoryRouter([{ path: `/${route}`, element }], {
      initialEntries: [
        `/${route}?page=3&marker=keep${route === "runs" ? "&policy_id=policy-a" : ""}#directory`,
      ],
    });
    render(<RouterProvider router={router} />);
    const footer = within(await screen.findByLabelText("任务操作"));
    const capacity = await footer.findByRole("combobox", { name: "每页条数" });
    const directoryReads = () =>
      reads.filter((url) => url.pathname === endpoint);
    expect(directoryReads()[0]?.searchParams.get("offset")).toBe("50");
    expect(directoryReads()[0]?.searchParams.get("limit")).toBe("25");
    await chooseSelect(capacity, "50 条/页");
    await waitFor(() =>
      expect(directoryReads().at(-1)?.searchParams.get("limit")).toBe("50"),
    );
    expect(directoryReads().at(-1)?.searchParams.get("offset")).toBe("0");
    const query = new URLSearchParams(router.state.location.search);
    expect(query.get("page")).toBeNull();
    expect(query.get("pageSize")).toBe("50");
    expect(query.get("marker")).toBe("keep");
    expect(router.state.location.hash).toBe("#directory");
    const updatedFooter = within(await screen.findByLabelText("任务操作"));
    fireEvent.click(updatedFooter.getByRole("button", { name: "下一页" }));
    await waitFor(() =>
      expect(directoryReads().at(-1)?.searchParams.get("offset")).toBe("50"),
    );
    expect(directoryReads().at(-1)?.searchParams.get("limit")).toBe("50");
  },
);
