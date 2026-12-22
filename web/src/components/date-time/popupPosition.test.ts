/** 窄屏范围面使用完整任务高度，默认选择/菜单仍按触发器上下余量定位。 */
import { afterEach, expect, it, vi } from "vitest";
import { positionPopup } from "../popupPosition";
afterEach(() => {
  document.body.replaceChildren();
  vi.restoreAllMocks();
});
it("fillHeight可选且遵守工作区和视口交集，不把复杂面分成半屏", () => {
  const workspace = document.createElement("main");
  const trigger = document.createElement("button");
  const popup = document.createElement("div");
  workspace.append(trigger);
  document.body.append(workspace, popup);
  vi.spyOn(workspace, "getBoundingClientRect").mockReturnValue(
    new DOMRect(200, 40, 600, 680),
  );
  vi.spyOn(trigger, "getBoundingClientRect").mockReturnValue(
    new DOMRect(220, 350, 200, 28),
  );
  vi.spyOn(popup, "getBoundingClientRect").mockReturnValue(
    new DOMRect(0, 0, 800, 800),
  );
  const normal = positionPopup({ trigger, popup, width: 800 });
  const full = positionPopup({ trigger, popup, width: 800, fillHeight: true });
  expect(full.top).toBe(48);
  expect(full.maxHeight).toBe(664);
  expect(full.width).toBe(584);
  expect(normal.maxHeight).toBeLessThan(full.maxHeight);
  expect(full.left).toBeGreaterThanOrEqual(208);
});
