/** 渐进展示高级参数；收起只隐藏内容，不卸载字段或丢弃本地草稿。 */
import { useId, useState, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";
import { Button } from "./Button";
import {
  Collapsible,
  CollapsibleTrigger,
  CollapsibleContent,
} from "./ui/collapsible";

export interface DisclosureProps {
  title: string;
  description?: string;
  children: ReactNode;
  defaultOpen?: boolean;
  /** 表单默认保留挂载；仅昂贵的只读证据使用 false 按需挂载。 */
  keepMounted?: boolean;
  /** 首次展开才加载内容，之后保留表单实例；用于含目录请求的低频配置。 */
  deferMount?: boolean;
}

/** 表单约束在隐藏字段中失败时自动展开，使站内校验反馈仍然可见。 */
export function Disclosure({
  title,
  description,
  children,
  defaultOpen = false,
  keepMounted = true,
  deferMount = false,
}: DisclosureProps) {
  const id = useId();
  const [open, setOpen] = useState(defaultOpen);
  const [visited, setVisited] = useState(defaultOpen);
  return (
    <Collapsible
      open={open}
      onOpenChange={(value) => {
        setOpen(value);
        if (value) setVisited(true);
      }}
      asChild
    >
      <section className="ui-disclosure">
        <CollapsibleTrigger asChild>
          <Button
            id={`${id}-trigger`}
            variant="quiet"
            className="ui-disclosure__trigger"
            aria-expanded={open}
            aria-controls={`${id}-content`}
            aria-describedby={description ? `${id}-description` : undefined}
          >
            <ChevronDown
              size={15}
              aria-hidden="true"
              className={open ? "ui-disclosure__chevron--open" : ""}
            />
            <span>{title}</span>
          </Button>
        </CollapsibleTrigger>
        {description && (
          <p id={`${id}-description`} className="ui-disclosure__description">
            {description}
          </p>
        )}
        <CollapsibleContent forceMount asChild>
          <div
            id={`${id}-content`}
            role="region"
            aria-labelledby={`${id}-trigger`}
            hidden={!open}
            className="ui-disclosure__content"
            onInvalidCapture={() => setOpen(true)}
          >
            {(open || (keepMounted && (!deferMount || visited))) && children}
          </div>
        </CollapsibleContent>
      </section>
    </Collapsible>
  );
}
