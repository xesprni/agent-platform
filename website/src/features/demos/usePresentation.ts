/** 展示偏好只属于当前视图。进出视口与标签页可见性仅控制图片挂载，不改写用户选择。 */
import {
  useLayoutEffect,
  useState,
  useSyncExternalStore,
  useRef,
  type RefObject,
} from "react";
import { mobileQuery, type Device } from "./scenes";

const narrow = matchMedia(mobileQuery);
const reduced = matchMedia("(prefers-reduced-motion: reduce)");

function onVisibility(listener: () => void): () => void {
  document.addEventListener("visibilitychange", listener);
  return () => document.removeEventListener("visibilitychange", listener);
}
export function useDevice(): Device {
  const [device, setDevice] = useState<Device>(() =>
    narrow.matches ? "mobile" : "desktop",
  );
  useLayoutEffect(() => {
    // 浏览器在切换显示表面时可能瞬间只剩一个像素。保留上次有效端型，避免误取另一套资源。
    const sync = (): void => {
      if (window.innerWidth > 1 && window.innerHeight > 1)
        setDevice(narrow.matches ? "mobile" : "desktop");
    };
    window.addEventListener("resize", sync);
    sync();
    return () => window.removeEventListener("resize", sync);
  }, []);
  return device;
}
export function useVisiblePage(): boolean {
  return useSyncExternalStore(onVisibility, () => !document.hidden);
}

interface Presentation {
  active: string | undefined;
  select: (id: string) => void;
}

/** 五个区域共享一个选择。用户点播优先到该区域离开，自动选择只比较真实可见高度。
 * 观察器负责进入和离开，滚动停止后合并计算，避免快速滑过时下载中间区域。
 */
export function usePresentation(
  container: RefObject<HTMLElement | null>,
): Presentation {
  const [active, setActive] = useState<string>();
  const manual = useRef<string | undefined>(undefined);
  const visible = useVisiblePage();
  useLayoutEffect(() => {
    if (!container.current || !visible) return;
    const boxes = Array.from(
      container.current.querySelectorAll<HTMLElement>("[data-demo]"),
    );
    let timer: number;
    function choose(): void {
      if (innerWidth <= 1 || innerHeight <= 1 || document.hidden) return;
      let best = 0;
      let id: string | undefined;
      for (const box of boxes) {
        const bounds = box.getBoundingClientRect();
        const height =
          Math.min(innerHeight, bounds.bottom) - Math.max(0, bounds.top);
        if (height <= 0) continue;
        if (box.dataset.demo === manual.current) {
          setActive(manual.current);
          return;
        }
        if (height > best) {
          best = height;
          id = box.dataset.demo;
        }
      }
      manual.current = undefined;
      setActive(id);
    }
    const schedule = (): void => {
      window.clearTimeout(timer);
      timer = window.setTimeout(choose, 100);
    };
    const observer = new IntersectionObserver(schedule);
    boxes.forEach((box) => observer.observe(box));
    window.addEventListener("scroll", schedule, { passive: true });
    window.addEventListener("resize", schedule);
    choose();
    return () => {
      observer.disconnect();
      window.clearTimeout(timer);
      window.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
    };
  }, [container, visible]);
  return {
    active: visible ? active : undefined,
    select(id) {
      manual.current = id;
      setActive(id);
    },
  };
}

/** 系统偏好发生变化时以新的系统选择为准，之后仍可单独切换当前视图。 */
export function useMotion(initial?: boolean): [boolean, () => void] {
  const [animate, setAnimate] = useState(() => initial ?? !reduced.matches);
  useLayoutEffect(() => {
    const sync = (): void => setAnimate(!reduced.matches);
    reduced.addEventListener("change", sync);
    return () => reduced.removeEventListener("change", sync);
  }, []);
  return [animate, () => setAnimate((value) => !value)];
}
