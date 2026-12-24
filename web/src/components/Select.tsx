import { useDebugMode, shortReference } from "./DebugMode";
/** 受控单选组件；自绘列表支持迁移现有 option，并保持模态焦点边界。 */
import {
  Children,
  Fragment,
  isValidElement,
  useId,
  useMemo,
  useLayoutEffect,
  useRef,
  useState,
  type ButtonHTMLAttributes,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { Check, ChevronDown, Search } from "lucide-react";
import type { ControlSize } from "./controls";
import { focusInvalidControl } from "./validation";
import { useOptionWindow } from "./useOptionWindow";
import { usePopupPresence } from "./overlay/usePopupPresence";
import {
  positionPopup,
  observePopupViewport,
  reusePosition,
} from "./popupPosition";
import { useOverlayActivity } from "./overlay/ModalSurface";

export interface SelectOption {
  value: string | number;
  label: string;
  disabled?: boolean;
  keywords?: string;
  group?: string;
}

export interface SelectChangeTarget {
  value: string;
  name?: string;
}
export interface SelectChangeEvent {
  target: SelectChangeTarget;
  currentTarget: SelectChangeTarget;
}
export interface SelectProps
  extends Omit<
    ButtonHTMLAttributes<HTMLButtonElement>,
    "value" | "onChange" | "children"
  > {
  value: string | number;
  onChange?: (event: SelectChangeEvent) => void;
  options?: readonly SelectOption[];
  children?: ReactNode;
  searchable?: boolean;
  placeholder?: string;
  searchPlaceholder?: string;
  controlSize?: ControlSize;
  /** 普通选项收紧宽度；长时区/模型可用wide，只有需要同行对齐时使用trigger。 */
  popupWidth?: "compact" | "wide" | "trigger";
  required?: boolean;
}
interface OptionElementProps {
  value?: string | number;
  label?: string;
  disabled?: boolean;
  children?: ReactNode;
}
interface OptionGroup {
  name?: string;
  options: { item: SelectOption; index: number }[];
}
class SelectLayout {
  static readonly minWidth = 160;
  static readonly compactMaxWidth = 240;
  static readonly wideMinWidth = 240;
  static readonly wideMaxWidth = 320;
  static readonly maxHeight = 320;
  static readonly typeaheadDelayMs = 700;
}

function textContent(children: ReactNode): string {
  return Children.toArray(children)
    .map((child) => {
      if (typeof child === "string" || typeof child === "number")
        return String(child);
      return isValidElement<OptionElementProps>(child)
        ? textContent(child.props.children)
        : "";
    })
    .join("");
}

/** 仅消费 option/optgroup/Fragment 的声明，不把原生 select 挂到页面。 */
function childOptions(
  children: ReactNode,
  parentDisabled = false,
  group?: string,
): SelectOption[] {
  return Children.toArray(children).flatMap((child) => {
    if (!isValidElement<OptionElementProps>(child)) return [];
    if (child.type === "option") {
      const label = child.props.label ?? textContent(child.props.children);
      return [
        {
          value: child.props.value ?? label,
          label,
          disabled: parentDisabled || child.props.disabled,
          group,
        },
      ];
    }
    if (child.type === Fragment || child.type === "optgroup")
      return childOptions(
        child.props.children,
        parentDisabled || child.props.disabled,
        child.type === "optgroup" ? child.props.label : group,
      );
    return [];
  });
}

/** 仅合并相邻同名分组，保持可视顺序与键盘索引，同时为读屏提供原生 optgroup 的分组语义。 */
function groupOptions(
  options: readonly SelectOption[],
  start: number,
  end: number,
): OptionGroup[] {
  const groups: OptionGroup[] = [];
  options.slice(start, end).forEach((item, offset) => {
    const index = start + offset;
    const previous = groups.at(-1);
    if (previous && previous.name === item.group)
      previous.options.push({ item, index });
    else groups.push({ name: item.group, options: [{ item, index }] });
  });
  return groups;
}

/** value 只由调用方更新；关闭不会提交，未知旧值仍显示且不会被自动替换。 */
export function Select({
  value,
  onChange,
  options,
  children,
  searchable = false,
  placeholder = "请选择",
  searchPlaceholder = "搜索选项",
  controlSize = "small",
  popupWidth = searchable ? "wide" : "compact",
  className = "",
  id: providedId,
  name,
  form,
  required,
  disabled,
  ...props
}: SelectProps) {
  const surfaceActive = useOverlayActivity();
  const surfaceActivity = useRef(surfaceActive);
  surfaceActivity.current = surfaceActive;
  const generatedId = useId();
  const id = providedId ?? generatedId;
  const trigger = useRef<HTMLButtonElement>(null);
  const popup = useRef<HTMLDivElement>(null);
  const listbox = useRef<HTMLDivElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const typeahead = useRef({ text: "", time: 0 });
  const [open, setOpen] = useState(false);
  const visible = open && surfaceActive;
  const painted = usePopupPresence(visible, popup);
  const [query, setQuery] = useState("");
  const [activeIndex, setActive] = useState<number | null>(-1);
  const [invalid, setInvalid] = useState(false);
  const [position, setPosition] = useState({
    transformOrigin: "",
    top: 0,
    left: 0,
    width: 0,
    maxHeight: SelectLayout.maxHeight,
  });
  const { enabled: debug } = useDebugMode();
  const available = useMemo(() => {
    const choices = options ?? childOptions(children);
    return debug
      ? choices
      : choices.map((item) => ({ ...item, label: shortReference(item.label) }));
  }, [options, children, debug]);
  const selected = useMemo(
    () => available.find((item) => String(item.value) === String(value)),
    [available, value],
  );
  const searchKeys = useMemo(
    () =>
      searchable && painted
        ? available.map((item) =>
            [item.label, item.value, item.keywords ?? ""]
              .join(" ")
              .toLocaleLowerCase(),
          )
        : [],
    [available, searchable, painted],
  );
  const normalized = query.trim().toLocaleLowerCase();
  const filtered = useMemo(() => {
    if (!painted) return [];
    if (!normalized) return available;
    return available.filter((_, index) =>
      searchKeys[index]?.includes(normalized),
    );
  }, [available, painted, normalized, searchKeys]);
  const enabled = useMemo(
    () => filtered.flatMap((item, index) => (item.disabled ? [] : [index])),
    [filtered],
  );
  // 搜索后直接使用已过滤结果的首个可用项，避免在输入事件内重复扫描。
  const active = activeIndex ?? enabled[0] ?? -1;
  const windowed = useOptionWindow({
    list: listbox,
    options: filtered,
    active,
    visible,
  });
  const groups = useMemo(
    () => groupOptions(filtered, windowed.start, windowed.end),
    [filtered, windowed.start, windowed.end],
  );
  const activeOption = filtered[active];
  const optionId = (index: number) => `${id}-option-${index}`;
  const listId = `${id}-listbox`;

  function close(restore = true) {
    if (restore && surfaceActivity.current) trigger.current?.focus();
    setOpen(false);
  }
  function show(last = false) {
    if (
      !surfaceActivity.current ||
      disabled ||
      trigger.current?.matches(":disabled")
    )
      return;
    setQuery("");
    const enabled = available
      .map((item, index) => (item.disabled ? -1 : index))
      .filter((index) => index >= 0);
    const selectedIndex = available.findIndex(
      (item) => String(item.value) === String(value) && !item.disabled,
    );
    setActive(
      last
        ? (enabled.at(-1) ?? -1)
        : selectedIndex >= 0
          ? selectedIndex
          : (enabled[0] ?? -1),
    );
    setOpen(true);
  }
  function choose(item: SelectOption | undefined) {
    if (
      !visible ||
      !item ||
      !surfaceActivity.current ||
      item.disabled ||
      disabled ||
      trigger.current?.matches(":disabled")
    )
      return;
    const target: SelectChangeTarget = { value: String(item.value), name };
    onChange?.({ target, currentTarget: target });
    close();
  }

  useLayoutEffect(() => {
    if (disabled) setOpen(false);
  }, [disabled]);
  useLayoutEffect(() => {
    if (!surfaceActive) {
      setOpen(false);
      typeahead.current = { text: "", time: 0 };
    }
  }, [surfaceActive]);
  useLayoutEffect(() => {
    if (invalid && (!required || value !== "" || disabled)) setInvalid(false);
  }, [invalid, required, value, disabled]);
  useLayoutEffect(() => {
    // portal 脱离原 fieldset，必须同步继承任务开始提交后的禁用状态。
    if (!visible || !trigger.current?.closest("fieldset")) return;
    const observer = new MutationObserver(() => {
      if (trigger.current?.matches(":disabled")) {
        setOpen(false);
        setInvalid(false);
      }
    });
    let ancestor = trigger.current?.parentElement;
    while (ancestor) {
      if (ancestor instanceof HTMLFieldSetElement)
        observer.observe(ancestor, {
          attributes: true,
          attributeFilter: ["disabled"],
        });
      ancestor = ancestor.parentElement;
    }
    return () => observer.disconnect();
  }, [visible]);
  useLayoutEffect(() => {
    if (!visible) return;
    function reposition() {
      if (!trigger.current || !popup.current) return;
      const triggerBounds = trigger.current.getBoundingClientRect();
      setPosition(
        reusePosition(
          positionPopup({
            trigger: trigger.current,
            triggerBounds,
            popup: popup.current,
            width:
              popupWidth === "trigger"
                ? Math.max(triggerBounds.width, SelectLayout.minWidth)
                : Math.max(
                    popupWidth === "wide"
                      ? SelectLayout.wideMinWidth
                      : SelectLayout.minWidth,
                    Math.min(
                      triggerBounds.width,
                      popupWidth === "wide"
                        ? SelectLayout.wideMaxWidth
                        : SelectLayout.compactMaxWidth,
                    ),
                  ),
            // 列表自身承担滚动，外壳 scrollHeight 只包含可见区，需补上被隐藏的选项高度。
            contentHeight:
              Math.max(
                popup.current.scrollHeight,
                popup.current.offsetHeight ||
                  popup.current.getBoundingClientRect().height,
              ) +
              (listbox.current
                ? Math.max(
                    0,
                    listbox.current.scrollHeight - listbox.current.clientHeight,
                  )
                : 0),
            maxHeight: SelectLayout.maxHeight,
          }),
        ),
      );
    }
    function outside(event: Event) {
      if (
        event.target instanceof Node &&
        !trigger.current?.contains(event.target) &&
        !popup.current?.contains(event.target)
      )
        close(false);
    }
    reposition();
    (searchable ? search.current : listbox.current)?.focus();
    document.addEventListener("pointerdown", outside);
    document.addEventListener("focusin", outside);
    const stopViewport = observePopupViewport(popup.current, reposition);
    const observer =
      typeof ResizeObserver !== "undefined"
        ? new ResizeObserver(reposition)
        : null;
    if (popup.current) observer?.observe(popup.current);
    if (trigger.current) observer?.observe(trigger.current);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("focusin", outside);
      stopViewport();
      observer?.disconnect();
    };
  }, [visible, searchable, popupWidth]);
  function handleKey(event: KeyboardEvent<HTMLElement>) {
    if (!surfaceActivity.current) return;
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      close();
      return;
    }
    if (event.key === "Tab") {
      close();
      return;
    }
    if (event.key === "Enter" || (!searchable && event.key === " ")) {
      event.preventDefault();
      choose(activeOption);
      return;
    }
    const current = enabled.indexOf(active);
    if (["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) {
      event.preventDefault();
      const next =
        event.key === "Home"
          ? 0
          : event.key === "End"
            ? enabled.length - 1
            : (current + (event.key === "ArrowUp" ? -1 : 1) + enabled.length) %
              enabled.length;
      windowed.keyboard.current = true;
      setActive(enabled[next] ?? -1);
    } else if (
      !searchable &&
      event.key.length === 1 &&
      !event.ctrlKey &&
      !event.metaKey &&
      !event.altKey
    ) {
      const now = Date.now();
      const prefix =
        (now - typeahead.current.time < SelectLayout.typeaheadDelayMs
          ? typeahead.current.text
          : "") + event.key.toLocaleLowerCase();
      typeahead.current = { text: prefix, time: now };
      const index = filtered.findIndex(
        (item) =>
          !item.disabled && item.label.toLocaleLowerCase().startsWith(prefix),
      );
      if (index >= 0) {
        windowed.keyboard.current = true;
        setActive(index);
      }
    }
  }
  const host =
    trigger.current?.closest('[role="dialog"], [role="alertdialog"]') ??
    document.body;
  return (
    <span className="ui-select">
      <button
        {...props}
        ref={trigger}
        id={id}
        type="button"
        role="combobox"
        name={undefined}
        className={`ui-select__trigger ui-control--${controlSize} ${className}`}
        disabled={disabled}
        aria-expanded={visible}
        aria-haspopup="listbox"
        aria-controls={visible ? listId : undefined}
        aria-required={required || undefined}
        aria-invalid={invalid || props["aria-invalid"]}
        aria-describedby={
          [props["aria-describedby"], invalid ? `${id}-error` : ""]
            .filter(Boolean)
            .join(" ") || undefined
        }
        data-select-open={visible ? "true" : undefined}
        onClick={(event) => {
          if (!surfaceActivity.current) return;
          props.onClick?.(event);
          if (event.defaultPrevented) return;
          if (open) close();
          else show();
        }}
        onKeyDown={(event) => {
          if (!surfaceActivity.current) return;
          props.onKeyDown?.(event);
          if (event.defaultPrevented) return;
          if (open) {
            handleKey(event);
            return;
          }
          if (["ArrowDown", "ArrowUp", "Enter", " "].includes(event.key)) {
            event.preventDefault();
            show(event.key === "ArrowUp");
          }
        }}
      >
        <span
          className={`ui-select__value${selected || value !== "" ? "" : " ui-select__placeholder"}`}
        >
          {selected?.label ??
            (value !== ""
              ? debug
                ? String(value)
                : shortReference(String(value))
              : placeholder)}
        </span>
        <ChevronDown size={14} aria-hidden="true" />
      </button>
      <input
        className="ui-select__validation"
        aria-hidden="true"
        tabIndex={-1}
        name={name}
        form={form}
        value={value}
        required={required}
        disabled={disabled}
        onChange={() => undefined}
        onInvalid={(event) => {
          event.preventDefault();
          setInvalid(true);
          if (surfaceActivity.current && trigger.current)
            focusInvalidControl(event.currentTarget, trigger.current);
        }}
      />
      {invalid && (
        <span id={`${id}-error`} role="alert" className="field-error">
          请选择一个选项。
        </span>
      )}
      {surfaceActive &&
        painted &&
        createPortal(
          <div
            ref={popup}
            aria-hidden={!visible || undefined}
            className="ui-select__popup"
            data-select-popup="true"
            tabIndex={-1}
            style={position}
            onKeyDown={handleKey}
          >
            {searchable && (
              <div className="ui-select__search">
                <Search size={14} aria-hidden="true" />
                <input
                  ref={search}
                  role="combobox"
                  aria-label={searchPlaceholder}
                  aria-expanded="true"
                  aria-controls={listId}
                  aria-activedescendant={
                    activeOption ? optionId(active) : undefined
                  }
                  autoComplete="off"
                  placeholder={searchPlaceholder}
                  value={query}
                  onChange={(event) => {
                    setQuery(event.target.value);
                    setActive(null);
                  }}
                />
              </div>
            )}
            <div
              ref={listbox}
              id={listId}
              role="listbox"
              tabIndex={-1}
              aria-labelledby={id}
              aria-activedescendant={
                activeOption ? optionId(active) : undefined
              }
              className="ui-select__options"
              onScroll={windowed.onScroll}
            >
              <div role="none" style={windowed.padding}>
                {activeOption &&
                  (active < windowed.start || active >= windowed.end) && (
                    <div
                      className="sr-only"
                      id={optionId(active)}
                      role="option"
                      aria-selected={
                        String(activeOption.value) === String(value)
                      }
                      aria-setsize={filtered.length}
                      aria-posinset={active + 1}
                    >
                      {activeOption.label}
                    </div>
                  )}
                {groups.map((group) => (
                  <div
                    key={group.options[0].index}
                    role={group.name ? "group" : "none"}
                    aria-label={group.name || undefined}
                  >
                    {group.name &&
                      filtered[group.options[0].index - 1]?.group !==
                        group.name && (
                        <div
                          style={windowed.rowStyle}
                          className="ui-select__group"
                          aria-hidden="true"
                        >
                          {group.name}
                        </div>
                      )}
                    {group.options.map(({ item, index }) => (
                      <div
                        key={String(item.value)}
                        id={optionId(index)}
                        role="option"
                        aria-label={item.label}
                        style={windowed.rowStyle}
                        aria-setsize={filtered.length}
                        aria-posinset={index + 1}
                        aria-selected={String(item.value) === String(value)}
                        aria-disabled={item.disabled || undefined}
                        className={`ui-select__option${index === active ? " ui-select__option--active" : ""}`}
                        data-option-index={index}
                        onMouseDown={(event) => event.preventDefault()}
                        onMouseMove={() => {
                          if (!item.disabled) setActive(index);
                        }}
                        onClick={() => choose(item)}
                      >
                        <span className="ui-select__check" aria-hidden="true">
                          {String(item.value) === String(value) && (
                            <Check size={14} />
                          )}
                        </span>
                        <span>{item.label}</span>
                      </div>
                    ))}
                  </div>
                ))}
              </div>
              {!filtered.length && (
                <p className="ui-select__empty" role="status">
                  没有匹配的选项
                </p>
              )}
            </div>
          </div>,
          host,
        )}
    </span>
  );
}
