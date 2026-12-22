/** 单个文档内的模态栈；最后一层退出才释放背景和 body 滚动。 */
interface ModalRegistration {
  host: HTMLElement;
  surface: HTMLElement;
  parent: HTMLElement | null;
  close: () => void;
}

interface ModalEntry extends ModalRegistration {
  trigger: HTMLElement | null;
  lastFocused: HTMLElement | null;
}

interface BackgroundState {
  inert: boolean;
  hidden: string | null;
}

class ModalDefaults {
  static readonly baseZIndex = 1000;
  static readonly focusableSelector =
    'button,a[href],input,select,textarea,[tabindex],[contenteditable="true"]';
}

function canFocus(element: HTMLElement): boolean {
  if (
    !element.isConnected ||
    element.matches(':disabled,input[type="hidden"]') ||
    element.closest('[inert],[hidden],[aria-hidden="true"]')
  )
    return false;
  const style = getComputedStyle(element);
  if (style.visibility === "hidden" || style.visibility === "collapse")
    return false;
  let ancestor: HTMLElement | null = element;
  while (ancestor) {
    if (getComputedStyle(ancestor).display === "none") return false;
    ancestor = ancestor.parentElement;
  }
  return true;
}

function controls(entry: ModalEntry): HTMLElement[] {
  return Array.from(
    entry.surface.querySelectorAll<HTMLElement>(
      ModalDefaults.focusableSelector,
    ),
  ).filter((element) => element.tabIndex >= 0 && canFocus(element));
}

/** 资源只存在于首层注册至末层销毁之间，不持有业务对象或异步请求。 */
class ModalStack {
  private entries: ModalEntry[] = [];
  private background = new Map<Element, BackgroundState>();
  private previousOverflow = "";
  private rootTrigger: HTMLElement | null = null;
  private observer: MutationObserver | null = null;
  private listeners = new Set<() => void>();

  /** 全局瞬态反馈跟随当前模态宿主，不能绕过背景隔离或落入inert区域。 */
  getActiveSurface = (): HTMLElement | null => this.top()?.surface ?? null;
  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };
  private notify(): void {
    this.listeners.forEach((listener) => listener());
  }

  register(registration: ModalRegistration): () => void {
    const trigger =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;
    if (this.entries.length === 0) {
      this.rootTrigger = trigger;
      this.previousOverflow = document.body.style.overflow;
      document.body.style.overflow = "hidden";
      document.addEventListener("keydown", this.onKey, true);
      document.addEventListener("keydown", this.onMenuTab);
      document.addEventListener("focusin", this.onFocus);
      this.observer = new MutationObserver(() => this.isolate());
      this.observer.observe(document.body, { childList: true });
    }
    const entry: ModalEntry = { ...registration, trigger, lastFocused: null };
    // React 首次提交会先运行子层 layout effect；父层仍应排在子层下方。
    const childIndex = this.entries.findIndex((candidate) =>
      this.isDescendant(candidate, entry.host),
    );
    if (childIndex < 0) this.entries.push(entry);
    else this.entries.splice(childIndex, 0, entry);

    this.isolate();
    this.notify();
    if (this.top() === entry) this.focusWithin(entry);
    return () => this.remove(entry);
  }

  requestClose(host: HTMLElement): void {
    const top = this.top();
    if (top?.host === host) top.close();
  }

  private top(): ModalEntry | undefined {
    return this.entries.at(-1);
  }

  private isDescendant(entry: ModalEntry, parent: HTMLElement): boolean {
    let ancestor = entry.parent;
    while (ancestor) {
      if (ancestor === parent) return true;
      ancestor =
        this.entries.find((candidate) => candidate.host === ancestor)?.parent ??
        null;
    }
    return false;
  }

  private restore(element: Element, previous: BackgroundState): void {
    if (previous.inert) element.setAttribute("inert", "");
    else element.removeAttribute("inert");
    if (previous.hidden === null) element.removeAttribute("aria-hidden");
    else element.setAttribute("aria-hidden", previous.hidden);
  }

  private isolate(): void {
    // 短暂保留的退场 Portal 可能在父任务仍打开时卸载，及时归还属性并释放引用。
    for (const [element, previous] of this.background) {
      if (element.parentElement !== document.body) {
        this.restore(element, previous);
        this.background.delete(element);
      }
    }
    const top = this.top();
    if (!top) return;
    for (const element of Array.from(document.body.children)) {
      let previous = this.background.get(element);
      if (!previous) {
        previous = {
          inert: element.hasAttribute("inert"),
          hidden: element.getAttribute("aria-hidden"),
        };
        this.background.set(element, previous);
      }
      if (element === top.host) this.restore(element, previous);
      else {
        element.setAttribute("inert", "");
        element.setAttribute("aria-hidden", "true");
      }
    }
    this.entries.forEach((entry, index) => {
      entry.host.style.zIndex = String(
        ModalDefaults.baseZIndex + index * 2 + 1,
      );
    });
  }

  private focusWithin(entry: ModalEntry): void {
    const available = controls(entry);
    const remembered = entry.lastFocused;
    const target =
      (remembered && canFocus(remembered) ? remembered : null) ??
      available.find((element) =>
        element.hasAttribute("data-dialog-initial"),
      ) ??
      available[0] ??
      entry.surface;
    target.focus();
  }

  private remove(entry: ModalEntry): void {
    const wasTop = this.top() === entry;
    this.entries = this.entries.filter((candidate) => candidate !== entry);
    const previous = this.background.get(entry.host);
    if (previous) this.restore(entry.host, previous);
    this.background.delete(entry.host);
    // 退出面仍可能绘制一小段时间，新注册的同层任务须盖住它。
    entry.host.style.zIndex = String(Number(entry.host.style.zIndex) - 1);

    const top = this.top();
    if (top) {
      this.isolate();
      if (wasTop) {
        if (
          entry.trigger &&
          top.host.contains(entry.trigger) &&
          canFocus(entry.trigger)
        )
          entry.trigger.focus();
        else this.focusWithin(top);
      }
      this.notify();
      return;
    }
    this.observer?.disconnect();
    this.observer = null;
    document.removeEventListener("keydown", this.onKey, true);
    document.removeEventListener("keydown", this.onMenuTab);
    document.removeEventListener("focusin", this.onFocus);
    this.background.forEach((state, element) => this.restore(element, state));
    this.background.clear();
    document.body.style.overflow = this.previousOverflow;
    const target =
      entry.trigger && canFocus(entry.trigger)
        ? entry.trigger
        : this.rootTrigger;
    this.rootTrigger = null;
    if (target && canFocus(target)) target.focus();
    this.notify();
  }

  private onFocus = (event: FocusEvent): void => {
    const top = this.top();
    if (!top) return;
    if (event.target instanceof HTMLElement && top.host.contains(event.target))
      top.lastFocused = event.target;
    else this.focusWithin(top);
  };

  private onKey = (event: KeyboardEvent): void => {
    const top = this.top();
    if (!top) return;
    // 先让菜单关闭并恢复自身触发器；Tab 的首尾循环在冒泡阶段再核对。
    if (
      (event.key === "Escape" || event.key === "Tab") &&
      event.target instanceof Element &&
      event.target.closest('[role="menu"], [data-select-popup]')
    )
      return;
    if (event.key === "Escape") {
      if (
        event.target instanceof Element &&
        event.target.closest(
          '[data-menu-open="true"], [data-select-open="true"], [data-tooltip-open="true"]',
        )
      )
        return;
      event.preventDefault();
      event.stopPropagation();
      top.close();
      return;
    }
    if (event.key !== "Tab") return;
    this.trapTab(event, top);
  };

  private onMenuTab = (event: KeyboardEvent): void => {
    const top = this.top();
    if (
      !top ||
      event.key !== "Tab" ||
      event.defaultPrevented ||
      !(event.target instanceof Element) ||
      !event.target.closest('[role="menu"], [data-select-popup]')
    )
      return;
    this.trapTab(event, top);
  };

  private trapTab(event: KeyboardEvent, top: ModalEntry): void {
    const available = controls(top);
    const first = available[0];
    const last = available.at(-1);
    if (!first || !last) {
      event.preventDefault();
      top.surface.focus();
      return;
    }
    const current = document.activeElement;
    const isWithinControls = available.some((item) => item === current);
    if (event.shiftKey && (current === first || !isWithinControls)) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && (current === last || !isWithinControls)) {
      event.preventDefault();
      first.focus();
    }
  }
}

export const modalStack = new ModalStack();
