/** 在确定的列宽内截断正文，只有实际溢出时才提供全文提示。 */
import { useRef } from "react";
import { Tooltip } from "./Tooltip";

export interface EllipsisTextProps {
  text: string;
  className?: string;
}
export function EllipsisText({ text, className = "" }: EllipsisTextProps) {
  const content = useRef<HTMLSpanElement>(null);
  function isTruncated() {
    const element = content.current;
    return Boolean(element && element.scrollWidth > element.clientWidth);
  }
  return (
    <span className={`ellipsis-container ${className}`}>
      <Tooltip content={text} canReveal={isTruncated} clickToToggle>
        <span ref={content} className="ellipsis-text" tabIndex={0}>
          {text}
        </span>
      </Tooltip>
    </span>
  );
}
