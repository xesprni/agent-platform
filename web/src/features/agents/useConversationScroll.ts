/** 会话消息区跟随最新内容；进入会话重置跟随，主动上翻后保留阅读位置。
 * 只操作内部viewport，不滚动页面；观察异步消息、流式正文及尺寸变化，隐藏/卸载释放资源。
 */
import { useCallback, useLayoutEffect, useRef, type RefObject } from "react";

class ConversationScroll {
  static readonly bottomTolerancePixels = 48;
}
interface ConversationScrollOptions {
  scopeKey: string;
  active: boolean;
  /** 消息/事件身份变化的轻量标记，亦为无ResizeObserver环境提供内容更新兜底。 */
  contentVersion: string;
}

export interface ConversationScrollControls {
  viewportRef: RefObject<HTMLDivElement>;
  contentRef: RefObject<HTMLDivElement>;
  /** 在更早消息提交DOM前记录正在阅读的消息位置。 */
  preparePrepend: () => void;
  followLatest: () => void;
}
export function useConversationScroll({
  scopeKey,
  active,
  contentVersion,
}: ConversationScrollOptions): ConversationScrollControls {
  const viewportRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const requestScroll = useRef<() => void>(() => undefined);
  const captureAnchor = useRef<() => void>(() => undefined);
  const resumeFollowing = useRef<() => void>(() => undefined);

  useLayoutEffect(() => {
    const viewport = viewportRef.current;
    const content = contentRef.current;
    if (!active || !viewport || !content) return;
    let following = true;
    let disposed = false;
    let frame: number | null = null;
    let previousTop = viewport.scrollTop;
    let anchor:
      | { element?: HTMLElement; offset: number; height: number; top: number }
      | undefined;
    const scrollToLatest = () => {
      if (disposed || viewport.clientHeight === 0) return;
      if (anchor) {
        // 以当前可见消息为锚；同期末尾新消息或浏览器原生锚定不会被误算成前插高度。
        viewport.scrollTop =
          anchor.element && viewport.contains(anchor.element)
            ? viewport.scrollTop +
              anchor.element.getBoundingClientRect().top -
              anchor.offset
            : anchor.top + viewport.scrollHeight - anchor.height;
        anchor = undefined;
        previousTop = viewport.scrollTop;
        return;
      }
      if (!following) return;
      viewport.scrollTop = Math.max(
        0,
        viewport.scrollHeight - viewport.clientHeight,
      );
      previousTop = viewport.scrollTop;
    };
    const schedule = () => {
      if (disposed || (!following && !anchor) || frame !== null) return;
      frame = window.requestAnimationFrame(() => {
        frame = null;
        scrollToLatest();
      });
    };
    const onScroll = () => {
      const nearBottom =
        viewport.scrollHeight - viewport.clientHeight - viewport.scrollTop <=
        ConversationScroll.bottomTolerancePixels;
      // 内容增长本身不代表用户离开底部；实际向上滚动才退出跟随。
      if (viewport.scrollTop < previousTop) following = nearBottom;
      else if (nearBottom) following = true;
      previousTop = viewport.scrollTop;
    };
    const onWheel = (event: WheelEvent) => {
      // 先响应上翻意图，避免同帧SSE尺寸更新抢在浏览器滚动前跳回底部。
      if (event.deltaY < 0) following = false;
    };
    viewport.addEventListener("scroll", onScroll, { passive: true });
    viewport.addEventListener("wheel", onWheel, { passive: true });
    const observer =
      typeof ResizeObserver === "undefined"
        ? undefined
        : new ResizeObserver(schedule);
    observer?.observe(viewport);
    observer?.observe(content);
    // 不支持尺寸观察时，正文子组件独立提交也要唤醒跟随滚动。
    const mutation = observer ? undefined : new MutationObserver(schedule);
    mutation?.observe(content, {
      childList: true,
      subtree: true,
      characterData: true,
    });
    requestScroll.current = schedule;
    captureAnchor.current = () => {
      following = false;
      const viewportTop = viewport.getBoundingClientRect().top;
      // 锚点按正常文档流排列，二分定位首个底边越过视口顶部的消息。
      const messages = content.querySelectorAll<HTMLElement>(
        "[data-message-id], [data-conversation-scroll-anchor]",
      );
      let left = 0;
      let right = messages.length;
      while (left < right) {
        const middle = Math.floor((left + right) / 2);
        if (messages[middle].getBoundingClientRect().bottom > viewportTop)
          right = middle;
        else left = middle + 1;
      }
      const element = messages[left];
      anchor = {
        element,
        offset: element?.getBoundingClientRect().top ?? 0,
        height: viewport.scrollHeight,
        top: viewport.scrollTop,
      };
    };
    resumeFollowing.current = () => {
      following = true;
      anchor = undefined;
      schedule();
    };
    scrollToLatest();
    return () => {
      disposed = true;
      requestScroll.current = () => undefined;
      captureAnchor.current = () => undefined;
      resumeFollowing.current = () => undefined;
      if (frame !== null) window.cancelAnimationFrame(frame);
      observer?.disconnect();
      mutation?.disconnect();
      viewport.removeEventListener("scroll", onScroll);
      viewport.removeEventListener("wheel", onWheel);
    };
  }, [scopeKey, active]);

  useLayoutEffect(() => {
    requestScroll.current();
  }, [contentVersion, scopeKey, active]);
  const preparePrepend = useCallback(() => captureAnchor.current(), []);
  const followLatest = useCallback(() => resumeFollowing.current(), []);
  return { viewportRef, contentRef, preparePrepend, followLatest };
}
