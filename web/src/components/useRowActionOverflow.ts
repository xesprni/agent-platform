/** 按实际列宽折叠操作，保留原组件挂载及其确认和结果核验状态。 */
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { ActionMenuItem } from "./ActionMenu";

class RowActionLayout {
  static readonly width = 80;
  static readonly gap = 6;
}
type OverflowItem = ActionMenuItem & {
  control: HTMLButtonElement | HTMLAnchorElement;
};
// 每帧先完成整批布局读取，再写入属性，避免行间反复强制布局。
const callbacks = new WeakMap<Element, (width: number) => void>();
const hosts = new Set<Element>();
const pending = new Set<Element>();
let observer: ResizeObserver | undefined;
let frame: number | undefined;
function schedule(host: Element) {
  if (!callbacks.has(host)) return;
  pending.add(host);
  frame ??= window.requestAnimationFrame(() => {
    frame = undefined;
    flushWidths();
  });
}
function flushWidths() {
  if (!pending.size) return;
  if (frame !== undefined) window.cancelAnimationFrame(frame);
  frame = undefined;
  const measurements = Array.from(pending, (element) => ({
    element,
    width: element.getBoundingClientRect().width,
  }));
  pending.clear();
  for (const { element, width } of measurements)
    callbacks.get(element)?.(width);
}
function scheduleAll() {
  hosts.forEach(schedule);
}

function observe(host: Element, update: (width: number) => void) {
  hosts.add(host);
  callbacks.set(host, update);
  if (typeof ResizeObserver !== "undefined") {
    observer ??= new ResizeObserver((entries) => {
      if (!entries) return scheduleAll();
      for (const entry of entries) schedule(entry.target);
    });
    observer.observe(host);
  } else if (hosts.size === 1) window.addEventListener("resize", scheduleAll);
  return () => {
    callbacks.delete(host);
    hosts.delete(host);
    pending.delete(host);
    observer?.unobserve?.(host);
    if (!hosts.size) {
      observer?.disconnect();
      observer = undefined;
      window.removeEventListener("resize", scheduleAll);
      if (frame !== undefined) window.cancelAnimationFrame(frame);
      frame = undefined;
    }
  };
}

export function useRowActionOverflow() {
  const root = useRef<HTMLDivElement>(null);
  const [items, setItems] = useState<OverflowItem[]>([]);
  useLayoutEffect(() => {
    const host = root.current;
    if (!host || !host.closest(".data-table")) return;
    const update = (width: number) => {
      const controls = Array.from(
        host.querySelectorAll<HTMLButtonElement | HTMLAnchorElement>(
          "button.ui-button, a",
        ),
      ).filter((node) => !node.closest(".row-actions__more"));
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
    const stop = observe(host, update);
    const mutation = new MutationObserver(() => schedule(host));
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
    schedule(host);
    return () => {
      stop();
      mutation.disconnect();
      host
        .querySelectorAll("[data-row-action-overflow]")
        .forEach((node) => node.removeAttribute("data-row-action-overflow"));
    };
  }, []);
  // 同轮挂载的所有行完成注册后统一初测。若首帧已处理则直接返回。
  useEffect(flushWidths, []);
  return { root, items };
}
