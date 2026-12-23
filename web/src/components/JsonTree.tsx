/** 有界 JSON 阅读树；折叠仅改变呈现，原文复制由外层保留完整值。 */
import { memo, useMemo, useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  ListCollapse,
  ListTree,
} from "lucide-react";
import { Button } from "./Button";

class JsonTreeLimits {
  static readonly visibleNodes = 600;
  static readonly depth = 32;
  static readonly characters = 100_000;
}
interface JsonRow {
  path: string;
  name: string;
  value: unknown;
  depth: number;
  branch: boolean;
  open: boolean;
  count: number;
}
function entries(value: unknown): [string, unknown][] {
  return value !== null && typeof value === "object"
    ? Object.entries(value)
    : [];
}
function primitiveClass(value: unknown): string {
  return typeof value === "string"
    ? "string"
    : typeof value === "number"
      ? "number"
      : "literal";
}

/** 默认展示根与首层；超大值降级原文，深层及宽数组使用可见节点预算。 */
export const JsonTree = memo(function JsonTree({
  value,
  text,
  initialExpandedKeys = [],
}: {
  value: unknown;
  text: string;
  initialExpandedKeys?: readonly string[];
}) {
  const [expandedDepth, setExpandedDepth] = useState(1);
  const [overrides, setOverrides] = useState<Map<string, boolean>>(
    () =>
      new Map(
        initialExpandedKeys.map((key) => [`$/${JSON.stringify(key)}`, true]),
      ),
  );
  const { rows, truncated } = useMemo(() => {
    const visible: JsonRow[] = [];
    let limited = false;
    const visit = (
      item: unknown,
      name: string,
      path: string,
      depth: number,
    ) => {
      if (visible.length >= JsonTreeLimits.visibleNodes) {
        limited = true;
        return;
      }
      const children = entries(item);
      const branch = item !== null && typeof item === "object";
      const open = branch && (overrides.get(path) ?? depth < expandedDepth);
      visible.push({
        path,
        name,
        value: item,
        depth,
        branch,
        open,
        count: children.length,
      });
      if (!open) return;
      if (depth >= JsonTreeLimits.depth && children.length) {
        limited = true;
        return;
      }
      for (const [key, child] of children) {
        if (visible.length >= JsonTreeLimits.visibleNodes) {
          limited = true;
          break;
        }
        visit(child, key, `${path}/${JSON.stringify(key)}`, depth + 1);
      }
    };
    if (text.length <= JsonTreeLimits.characters) visit(value, "JSON", "$", 0);
    return { rows: visible, truncated: limited };
  }, [value, text, overrides, expandedDepth]);
  if (text.length > JsonTreeLimits.characters)
    return (
      <>
        <p className="json-tree__notice">数据较大，已使用完整原文视图。</p>
        <pre className="json-view" tabIndex={0}>
          <code>{text}</code>
        </pre>
      </>
    );
  return (
    <div className="json-tree">
      <div className="json-tree__tools" role="group" aria-label="JSON 展开操作">
        <Button
          variant="quiet"
          icon={<ListTree size={14} aria-hidden="true" />}
          onClick={() => {
            setExpandedDepth(JsonTreeLimits.depth);
            setOverrides(new Map());
          }}
        >
          展开全部
        </Button>
        <Button
          variant="quiet"
          icon={<ListCollapse size={14} aria-hidden="true" />}
          onClick={() => {
            setExpandedDepth(0);
            setOverrides(new Map());
          }}
        >
          收起全部
        </Button>
      </div>
      <div
        className="json-tree__body"
        role="group"
        aria-label="JSON 数据"
        tabIndex={0}
      >
        {rows.map((row) => (
          <div
            key={row.path}
            className="json-tree__row"
            style={{ paddingInlineStart: `${row.depth * 18 + 8}px` }}
          >
            {row.branch ? (
              <Button
                variant="quiet"
                className="json-tree__branch"
                aria-expanded={row.open}
                aria-label={`${row.open ? "折叠" : "展开"} ${row.name}`}
                onClick={() =>
                  setOverrides((current) =>
                    new Map(current).set(row.path, !row.open),
                  )
                }
              >
                {row.open ? (
                  <ChevronDown size={14} aria-hidden="true" />
                ) : (
                  <ChevronRight size={14} aria-hidden="true" />
                )}
                <span className="json-token--key">
                  {row.path === "$" ? row.name : JSON.stringify(row.name)}
                </span>
                <span className="json-tree__summary">
                  {Array.isArray(row.value)
                    ? `[${row.count} 项]`
                    : `{${row.count} 个字段}`}
                </span>
              </Button>
            ) : (
              <div className="json-tree__leaf">
                <span className="json-token--key">
                  {row.path === "$" ? row.name : JSON.stringify(row.name)}
                </span>
                <span className="json-tree__separator">:</span>
                <span className={`json-token--${primitiveClass(row.value)}`}>
                  {JSON.stringify(row.value) ?? "未提供"}
                </span>
              </div>
            )}
          </div>
        ))}
        {truncated && (
          <p className="json-tree__notice">
            结构视图已达到显示上限，请折叠其他分支后查看，或复制完整内容。
          </p>
        )}
      </div>
    </div>
  );
});
