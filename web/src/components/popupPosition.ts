/** 菜单和选择列表共用几何计算；portal 逃离裁切后仍遵守当前任务的可视边界。 */
interface PopupBoundary {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

export interface PopupPositionOptions {
  trigger: HTMLElement;
  triggerBounds?: DOMRect;
  popup: HTMLElement;
  width: number;
  /** 内部滚动列表需提供完整内容高度，避免外壳限高后丢失真实展开需求。 */
  contentHeight?: number;
  maxHeight?: number;
  align?: "start" | "end";
  viewportGap?: number;
  /** 窄屏复杂选择面可占用完整任务边界高度，不被触发器分成半屏。 */
  fillHeight?: boolean;
}

class PopupLayout {
  static readonly viewportGap = 8;
  static readonly triggerGap = 4;
}

/** 活动 dialog 优先于背后的工作区；零尺寸（例如尚未布局）时使用视口。 */
function popupBoundary(trigger: HTMLElement, gap: number): PopupBoundary {
  const scope =
    trigger.closest('[role="dialog"], [role="alertdialog"]') ??
    trigger.closest("[data-workspace-boundary], main");
  const bounds = scope?.getBoundingClientRect();
  return {
    left: Math.max(gap, bounds?.width ? bounds.left + gap : gap),
    top: Math.max(gap, bounds?.height ? bounds.top + gap : gap),
    right: Math.min(
      window.innerWidth - gap,
      bounds?.width ? bounds.right - gap : window.innerWidth - gap,
    ),
    bottom: Math.min(
      window.innerHeight - gap,
      bounds?.height ? bounds.bottom - gap : window.innerHeight - gap,
    ),
  };
}

/** 结合上下余量翻转，并约束宽度和横向位置，避免首列菜单落入侧导航。 */
export function positionPopup({
  trigger,
  popup,
  triggerBounds,
  width: desiredWidth,
  contentHeight: intrinsicHeight,
  maxHeight = Number.POSITIVE_INFINITY,
  align = "start",
  viewportGap = PopupLayout.viewportGap,
  fillHeight = false,
}: PopupPositionOptions): {
  top: number;
  left: number;
  width: number;
  maxHeight: number;
  transformOrigin: string;
} {
  const bounds = triggerBounds ?? trigger.getBoundingClientRect();
  const boundary = popupBoundary(trigger, viewportGap);
  const width = Math.max(
    0,
    Math.min(desiredWidth, boundary.right - boundary.left),
  );
  if (fillHeight) {
    const desiredLeft = align === "end" ? bounds.right - width : bounds.left;
    return {
      transformOrigin: "center",
      top: boundary.top,
      left: Math.max(
        boundary.left,
        Math.min(desiredLeft, boundary.right - width),
      ),
      width,
      maxHeight: Math.min(
        maxHeight,
        Math.max(0, boundary.bottom - boundary.top),
      ),
    };
  }
  const below = Math.max(
    0,
    boundary.bottom - bounds.bottom - PopupLayout.triggerGap,
  );
  const above = Math.max(0, bounds.top - boundary.top - PopupLayout.triggerGap);
  const contentHeight = Math.min(
    maxHeight,
    intrinsicHeight ??
      Math.max(
        popup.scrollHeight,
        popup.offsetHeight || popup.getBoundingClientRect().height,
      ),
  );
  const placeAbove = contentHeight > below && above > below;
  const availableHeight = Math.min(maxHeight, placeAbove ? above : below);
  const height = Math.min(contentHeight, availableHeight);
  const desiredLeft = align === "end" ? bounds.right - width : bounds.left;
  return {
    transformOrigin: `${align === "end" ? "right" : "left"} ${placeAbove ? "bottom" : "top"}`,
    top: Math.max(
      boundary.top,
      Math.min(
        placeAbove
          ? bounds.top - height - PopupLayout.triggerGap
          : bounds.bottom + PopupLayout.triggerGap,
        boundary.bottom - height,
      ),
    ),
    left: Math.max(
      boundary.left,
      Math.min(desiredLeft, boundary.right - width),
    ),
    width,
    maxHeight: availableHeight,
  };
}

/** 用于 setState，坐标与展开方向均未变化时沿用上次引用。 */
export function reusePosition<T extends object>(next: T) {
  return (previous: T): T => {
    for (const key in next) if (next[key] !== previous[key]) return next;
    return previous;
  };
}

/** 捕获外部滚动并按帧合并，窗口尺寸变化同步定位，列表内部滚动不改变浮层锚点。 */
export function observePopupViewport(
  popup: HTMLElement | null,
  reposition: () => void,
) {
  let frame: number | undefined;
  function schedule(event: Event) {
    if (event.target instanceof Node && popup?.contains(event.target)) return;
    frame ??= window.requestAnimationFrame(() => {
      frame = undefined;
      reposition();
    });
  }
  window.addEventListener("resize", reposition);
  window.addEventListener("scroll", schedule, true);
  return () => {
    window.removeEventListener("resize", reposition);
    window.removeEventListener("scroll", schedule, true);
    if (frame !== undefined) window.cancelAnimationFrame(frame);
  };
}
