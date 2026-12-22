/** 自绘 Select 的真实交互辅助；仅通过可访问控件和表单输入读取，不调用组件内部状态。 */
import { fireEvent, screen, waitFor, within } from "@testing-library/react";

type SelectControl = HTMLElement | string;
type OptionName = string | RegExp;
function controlElement(control: SelectControl): HTMLElement {
  return typeof control === "string"
    ? screen.getByRole("combobox", { name: control })
    : control;
}

/** 打开指定下拉并等待可访问选项；调用方可检查 aria-disabled 或继续选择。 */
export async function findSelectOption(
  control: SelectControl,
  name: OptionName,
): Promise<HTMLElement> {
  const trigger = await waitFor(() => {
    const element = controlElement(control);
    if (element.matches(":disabled")) throw new Error("等待下拉可交互。");
    return element;
  });
  if (trigger.getAttribute("aria-expanded") !== "true")
    fireEvent.click(trigger);
  const listId = trigger.getAttribute("aria-controls");
  const list = listId ? document.getElementById(listId) : null;
  if (!list) throw new Error("下拉未打开；请确认控件未被禁用。");
  return within(list).findByRole("option", {
    name,
  });
}

/** 用可见选项名称完成选择；取消和禁用行为继续由真实组件处理。 */
export async function chooseSelect(
  control: SelectControl,
  name: OptionName,
): Promise<void> {
  const option = await findSelectOption(control, name);
  if (option.getAttribute("aria-disabled") === "true")
    throw new Error("不能选择禁用选项。");
  fireEvent.click(option);
}

/** 读取控件对应的语义化表单值，适合验证显示文本和提交值不同的选项。 */
export function readSelectedValue(control: SelectControl): string {
  const input = controlElement(control)
    .closest(".ui-select")
    ?.querySelector("input");
  if (!(input instanceof HTMLInputElement)) throw new Error("下拉缺少表单值。");
  return input.value;
}
