/** 小型参数帮助，鼠标、键盘和触屏共用相同内容。 */
import { CircleHelp } from "lucide-react";
import type { ReactNode } from "react";
import { Tooltip } from "./Tooltip";

export interface HelpTipProps {
  label: string;
  children: ReactNode;
}
export function HelpTip({ label, children }: HelpTipProps) {
  return (
    <Tooltip content={children} clickToToggle>
      <button className="ui-help-tip" type="button" aria-label={label}>
        <CircleHelp size={13} aria-hidden="true" />
      </button>
    </Tooltip>
  );
}
