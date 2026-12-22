/** 在确定的列宽内截断正文，只有实际溢出时才提供全文提示。 */
import { useLayoutEffect, useRef, useState } from "react";
import { Tooltip } from "./Tooltip";

export interface EllipsisTextProps {
  text: string;
  className?: string;
}
export function EllipsisText({ text, className = "" }: EllipsisTextProps) {
  const content = useRef<HTMLSpanElement>(null);
  const [overflow, setOverflow] = useState(false);
  useLayoutEffect(() => {
    const measure = () => {
      const element = content.current;
      setOverflow(
        Boolean(element && element.scrollWidth > element.clientWidth),
      );
    };
    measure();
    const observer =
      typeof ResizeObserver === "undefined"
        ? undefined
        : new ResizeObserver(measure);
    if (content.current) observer?.observe(content.current);
    window.addEventListener("resize", measure);
    return () => {
      observer?.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, [text]);
  return (
    <span className={`ellipsis-container ${className}`}>
      <Tooltip content={text} disabled={!overflow} clickToToggle>
        <span
          ref={content}
          className="ellipsis-text"
          tabIndex={overflow ? 0 : undefined}
        >
          {text}
        </span>
      </Tooltip>
    </span>
  );
}
