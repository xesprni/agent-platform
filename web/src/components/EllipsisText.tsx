import { useDebugMode, publicText } from "./DebugMode";
/** 截断提示只在交互时测量。键盘导航前准备相邻停靠点，不代替浏览器移动焦点。 */
import { useLayoutEffect, useRef } from "react";
import { Tooltip } from "./Tooltip";

export interface EllipsisTextProps {
  text: string;
  className?: string;
}

function isTruncated(element: HTMLElement): boolean {
  return element.scrollWidth > element.clientWidth;
}

/** 只把确定可顺序聚焦的普通控件作为边界，单选组的停靠项由浏览器决定。 */
function isStop(node: HTMLElement): boolean {
  const text = node.classList.contains("ellipsis-text");
  if (!text && node.tabIndex !== 0) return false;
  if (
    node.matches(':disabled, input[type="hidden"], input[type="radio"]') ||
    node.closest("[hidden], [inert]") ||
    node.checkVisibility?.({ visibilityProperty: true }) === false
  )
    return false;
  if (!text || isTruncated(node)) return true;
  // 前一次 Tab 可能被编辑器取消，未真正聚焦的候选不会收到 blur。
  if (node.hasAttribute("tabindex")) node.removeAttribute("tabindex");
  return false;
}

/** 顺着本次 Tab 方向查找，遇到普通控件或首个截断项即停止，不预读后续行。 */
function adjacentStop(
  root: Element,
  start: Element,
  reverse: boolean,
): HTMLElement | null {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
  walker.currentNode = start;
  const step = () => (reverse ? walker.previousNode() : walker.nextNode());
  let node: Node | null;
  if (reverse && start === root) {
    // 从页面或模态末端反向进入时，从最后一个后代开始检查。
    let last = root;
    while (last.lastElementChild) last = last.lastElementChild;
    walker.currentNode = last;
    node = last;
  } else {
    node = step();
  }
  while (node && node !== root) {
    if (node instanceof HTMLElement && isStop(node)) return node;
    node = step();
  }
  return null;
}

function prepareTab(event: KeyboardEvent) {
  if (
    event.key !== "Tab" ||
    event.defaultPrevented ||
    event.ctrlKey ||
    event.metaKey ||
    event.altKey
  )
    return;
  const start = document.activeElement ?? document.body;
  const dialog = start.closest('[aria-modal="true"]');
  const next =
    adjacentStop(dialog ?? document.body, start, event.shiftKey) ??
    (dialog && adjacentStop(dialog, dialog, event.shiftKey));
  if (next?.classList.contains("ellipsis-text")) next.tabIndex = 0;
}

// 所有单元格共用一次捕获，先于模态层检查首尾边界。最后一项卸载时释放。
let mounted = 0;
function registerKeyboard() {
  if (++mounted === 1) window.addEventListener("keydown", prepareTab, true);
  return () => {
    if (--mounted === 0)
      window.removeEventListener("keydown", prepareTab, true);
  };
}

export function EllipsisText({ text, className = "" }: EllipsisTextProps) {
  const { enabled } = useDebugMode();
  const visible = enabled ? text : publicText(text);
  const content = useRef<HTMLSpanElement>(null);
  useLayoutEffect(registerKeyboard, []);
  return (
    <span className={`ellipsis-container ${className}`}>
      <Tooltip
        content={visible}
        canReveal={() =>
          Boolean(content.current && isTruncated(content.current))
        }
        clickToToggle
      >
        <span
          ref={content}
          className="ellipsis-text"
          onBlur={(event) => event.currentTarget.removeAttribute("tabindex")}
        >
          {visible}
        </span>
      </Tooltip>
    </span>
  );
}
