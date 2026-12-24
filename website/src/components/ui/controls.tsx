/** 按项目 shadcn/ui 的 Button 和 Textarea 契约裁剪。官网使用独立样式，不依赖管理台构建。 */
import type { ComponentProps, ReactElement } from "react";
type Intent = "default" | "outline" | "ghost";
type ButtonProps = ComponentProps<"button"> & { variant?: Intent };
export function Button({
  type = "button",
  variant = "default",
  className = "",
  ...props
}: ButtonProps): ReactElement {
  return (
    <button
      type={type}
      data-slot="button"
      className={`button ${variant} ${className}`}
      {...props}
    />
  );
}
export function Textarea(props: ComponentProps<"textarea">): ReactElement {
  return <textarea data-slot="textarea" {...props} />;
}
export function Slider(
  props: Omit<ComponentProps<"input">, "type">,
): ReactElement {
  return <input data-slot="slider" type="range" {...props} />;
}
