/** 固定行高的选择列表。标题占独立行，键盘索引和 aria 位置始终只计选项。 */
import {
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type RefObject,
} from "react";
import type { SelectOption } from "./Select";

class OptionWindow {
  static readonly threshold = 100;
  static readonly height = 44;
  static readonly overscan = 4;
  static readonly viewportRows = 8;
}

interface WindowOptions {
  list: RefObject<HTMLDivElement>;
  options: readonly SelectOption[];
  active: number;
  visible: boolean;
}

export function useOptionWindow({
  list,
  options,
  active,
  visible,
}: WindowOptions) {
  const [firstRow, setFirstRow] = useState(0);
  const keyboard = useRef(false);
  const { height, overscan, viewportRows } = OptionWindow;
  const layout = useMemo(() => {
    if (options.length <= OptionWindow.threshold) return;
    const rows: number[] = [];
    const indices: number[] = [];
    options.forEach((option, index) => {
      if (option.group && option.group !== options[index - 1]?.group)
        indices.push(index);
      rows.push(indices.length);
      indices.push(index);
    });
    return { rows, indices };
  }, [options]);
  // 筛选缩短列表时，旧滚动位置可能超过末行。重置滚动前的首帧也必须保持窗口上限。
  const anchor = layout
    ? Math.min(firstRow, Math.max(0, layout.indices.length - viewportRows))
    : 0;
  const start = layout ? layout.indices[Math.max(0, anchor - overscan)] : 0;
  const end =
    layout?.indices[anchor + viewportRows + overscan] ?? options.length;
  const top = layout
    ? layout.rows[start] -
      Number(
        Boolean(
          options[start]?.group &&
            options[start - 1]?.group !== options[start].group,
        ),
      )
    : 0;
  const bottom = layout ? layout.indices.length - layout.rows[end - 1] - 1 : 0;
  const previous = useRef<readonly SelectOption[]>();
  useLayoutEffect(() => {
    const element = list.current;
    if (!visible || !element) {
      previous.current = undefined;
      return;
    }
    const reset = previous.current !== options;
    previous.current = options;
    const navigate = keyboard.current;
    keyboard.current = false;
    if (!reset && !navigate) return;
    if (reset) element.scrollTop = 0;
    if (layout) {
      const offset = (layout.rows[active] ?? 0) * height;
      const viewport = element.clientHeight || viewportRows * height;
      if (offset < element.scrollTop) element.scrollTop = offset;
      else if (offset + height > element.scrollTop + viewport)
        element.scrollTop = offset + height - viewport;
      setFirstRow(Math.floor(element.scrollTop / height));
    } else {
      const option = element.querySelector<HTMLElement>(
        `[data-option-index="${active}"]`,
      );
      if (navigate) option?.scrollIntoView?.({ block: "nearest" });
      else if (
        option &&
        option.offsetTop + option.offsetHeight > element.clientHeight
      )
        element.scrollTop = option.offsetTop - element.offsetTop;
    }
  }, [active, options, visible, layout, list, height, viewportRows]);
  return {
    start,
    end,
    keyboard,
    rowStyle: layout ? { height, overflow: "hidden" } : undefined,
    padding: layout
      ? { paddingTop: top * height, paddingBottom: bottom * height }
      : undefined,
    onScroll: layout
      ? () => setFirstRow(Math.floor((list.current?.scrollTop ?? 0) / height))
      : undefined,
  };
}
