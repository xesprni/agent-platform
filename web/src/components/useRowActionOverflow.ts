/** 按实际列宽折叠操作，保留原组件挂载及其确认和结果核验状态。 */
import { useLayoutEffect, useRef, useState } from "react";
import type { ActionMenuItem } from "./ActionMenu";

class RowActionLayout {
  static readonly width = 80;
  static readonly gap = 6;
}
type OverflowItem = ActionMenuItem & {
  control: HTMLButtonElement | HTMLAnchorElement;
};
export function useRowActionOverflow() {
  const root = useRef<HTMLDivElement>(null);
  const [items, setItems] = useState<OverflowItem[]>([]);
  useLayoutEffect(() => {
    const host = root.current;
    if (!host || !host.closest(".data-table")) return;
    let disposed = false;
    const update = () => {
      if (disposed) return;
      const controls = Array.from(
        host.querySelectorAll<HTMLButtonElement | HTMLAnchorElement>(
          "button.ui-button, a",
        ),
      ).filter((node) => !node.closest(".row-actions__more"));
      const width = host.getBoundingClientRect().width;
      const capacity = Math.max(
        1,
        Math.floor(
          (width + RowActionLayout.gap) /
            (RowActionLayout.width + RowActionLayout.gap),
        ),
      );
      const visible =
        width > 0 && controls.length > capacity
          ? capacity - 1
          : controls.length;
      const next: OverflowItem[] = [];
      controls.forEach((control, index) => {
        const overflow = index >= visible;
        control.toggleAttribute("data-row-action-overflow", overflow);
        if (!overflow) return;
        next.push({
          control,
          id: String(index),
          label:
            control.textContent?.trim() ||
            control.getAttribute("aria-label") ||
            "操作",
          disabled:
            control instanceof HTMLButtonElement
              ? control.disabled
              : control.getAttribute("aria-disabled") === "true",
          danger:
            control.dataset.actionTone === "danger" ||
            control.classList.contains("delivery-target-action--danger") ||
            control.classList.contains("ui-button--danger"),
          onSelect: () => {
            if (control.isConnected) control.click();
          },
        });
      });
      setItems((previous) =>
        previous.length === next.length &&
        previous.every(
          (item, index) =>
            item.control === next[index].control &&
            item.label === next[index].label &&
            item.disabled === next[index].disabled &&
            item.danger === next[index].danger,
        )
          ? previous
          : next,
      );
    };
    let queued = false;
    const schedule = () => {
      if (queued) return;
      queued = true;
      queueMicrotask(() => {
        queued = false;
        update();
      });
    };
    const resize =
      typeof ResizeObserver === "undefined"
        ? undefined
        : new ResizeObserver(schedule);
    resize?.observe(host);
    window.addEventListener("resize", schedule);
    const mutation = new MutationObserver(schedule);
    mutation.observe(host, {
      childList: true,
      characterData: true,
      subtree: true,
      attributes: true,
      attributeFilter: [
        "disabled",
        "aria-disabled",
        "aria-label",
        "data-action-tone",
      ],
    });
    update();
    return () => {
      disposed = true;
      resize?.disconnect();
      window.removeEventListener("resize", schedule);
      mutation.disconnect();
      host
        .querySelectorAll("[data-row-action-overflow]")
        .forEach((node) => node.removeAttribute("data-row-action-overflow"));
    };
  }, []);
  return { root, items };
}
