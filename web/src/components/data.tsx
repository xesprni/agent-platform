/** 有界数据展示与页签控制；分页参数和内容仍由调用方管理。 */
import { useId, useLayoutEffect, useRef, type ReactNode } from "react";
import { ApiDefaults } from "../api/client";
import { PaginationDefaults } from "../hooks/usePagination";
import { Button } from "./Button";
import { Select } from "./Select";
import { TabsRoot, TabsList, TabsTrigger } from "./ui/tabs";
export interface PaginationProps {
  page: number;
  total: number;
  onChange: (page: number) => void;
  pageSize?: number;
  /** 由调用方提供允许的页容量；改变容量时调用方负责重置页码。 */
  pageSizeOptions?: readonly number[];
  onPageSizeChange?: (pageSize: number) => void;
}
export function Pagination({
  page,
  total,
  onChange,
  pageSize = ApiDefaults.pageSize,
  pageSizeOptions = PaginationDefaults.pageSizeOptions,
  onPageSizeChange,
}: PaginationProps) {
  return (
    <nav className="pagination" aria-label="列表分页">
      <span>
        共 {total} 条 <span className="pagination-page">第 {page + 1} 页</span>
      </span>
      {onPageSizeChange && (
        <Select
          aria-label="每页条数"
          value={pageSize}
          onChange={(event) => {
            const next = Number(event.target.value);
            if (pageSizeOptions.includes(next)) onPageSizeChange(next);
          }}
          options={pageSizeOptions.map((size) => ({
            value: size,
            label: `${size} 条/页`,
          }))}
          className="pagination-size"
        />
      )}
      <Button disabled={page === 0} onClick={() => onChange(page - 1)}>
        上一页
      </Button>
      <Button
        disabled={(page + 1) * pageSize >= total}
        onClick={() => onChange(page + 1)}
      >
        下一页
      </Button>
    </nav>
  );
}
export function DataTable({
  children,
  label,
  className = "",
  density = "compact",
  fixedColumns = "none",
  stickyHeader = true,
}: DataTableProps) {
  return (
    <div
      className={`table-scroll data-table data-table--${density} data-table--fixed-${fixedColumns}${stickyHeader ? " data-table--sticky-header" : ""} ${className}`}
      role="region"
      aria-label={label}
      tabIndex={0}
    >
      <table>
        <caption className="sr-only">{label}</caption>
        {children}
      </table>
    </div>
  );
}
export interface DataTableProps {
  children: ReactNode;
  label: string;
  className?: string;
  density?: "compact" | "comfortable";
  /** 只有目录明确知道主列/操作列时启用，不能把证据表最后一列猜成操作。 */
  fixedColumns?: "none" | "first" | "last" | "both";
  stickyHeader?: boolean;
}
export interface TabItem<T extends string> {
  value: T;
  label: string;
  disabled?: boolean;
}
export interface TabsProps<T extends string> {
  /** 多个页签共用动态内容区时关联同一面板。 */
  panelId?: string;
  items: TabItem<T>[];
  value: T;
  onChange: (value: T) => void;
  label?: string;
}
/** 页签使用手动激活，方向键只移动焦点，Enter/空格选择内容。 */
export function Tabs<T extends string>({
  items,
  value,
  onChange,
  label = "内容页签",
  panelId,
}: TabsProps<T>) {
  const id = useId();
  const container = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const list = container.current;
    if (!list) return;
    const revealSelected = () => {
      const selected = list.querySelector<HTMLButtonElement>(
        'button[aria-selected="true"]',
      );
      if (!selected) return;
      const bounds = list.getBoundingClientRect();
      const button = selected.getBoundingClientRect();
      // 只滚动页签容器，不移动页面或抢焦点；仅选择或容器尺寸变化时处理。
      if (button.left < bounds.left)
        list.scrollLeft += button.left - bounds.left;
      else if (button.right > bounds.right)
        list.scrollLeft += button.right - bounds.right;
    };
    revealSelected();
    if (typeof ResizeObserver !== "undefined") {
      const observer = new ResizeObserver(revealSelected);
      observer.observe(list);
      return () => observer.disconnect();
    }
    window.addEventListener("resize", revealSelected);
    return () => window.removeEventListener("resize", revealSelected);
  }, [value]);
  return (
    <TabsRoot value={value} activationMode="manual" asChild>
      <TabsList
        ref={container}
        className="tabs"
        aria-label={label}
        onKeyDownCapture={(event) => {
          if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key))
            return;
          const buttons = Array.from(
            event.currentTarget.querySelectorAll<HTMLButtonElement>(
              "button:not(:disabled)",
            ),
          );
          const current = buttons.findIndex(
            (button) => button === document.activeElement,
          );
          if (!buttons.length) return;
          event.preventDefault();
          const next =
            event.key === "Home"
              ? 0
              : event.key === "End"
                ? buttons.length - 1
                : (current +
                    (event.key === "ArrowRight" ? 1 : -1) +
                    buttons.length) %
                  buttons.length;
          buttons[next]?.focus();
        }}
      >
        {items.map((item) => (
          <TabsTrigger
            type="button"
            value={item.value}
            id={`${id}-${item.value}`}
            key={item.value}
            {...(panelId ? { "aria-controls": panelId } : {})}
            aria-selected={value === item.value}
            tabIndex={value === item.value ? 0 : -1}
            disabled={item.disabled}
            onClick={() => {
              if (value !== item.value) onChange(item.value);
            }}
          >
            {item.label}
          </TabsTrigger>
        ))}
      </TabsList>
    </TabsRoot>
  );
}
