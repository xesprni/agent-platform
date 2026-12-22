/** 统一动作层级；loading 只表示请求处理中，不推断服务端结果。 */
import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from "react";
import { LoaderCircle } from "lucide-react";
import { Tooltip } from "./Tooltip";
import type { ControlSize } from "./controls";
import { Button as ShadcnButton } from "./ui/button";
export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: "primary" | "secondary" | "quiet" | "danger";
  loading?: boolean;
  icon?: ReactNode;
  size?: ControlSize;
}
export const Button = forwardRef<HTMLButtonElement, ButtonProps>(
  function Button(
    {
      variant = "secondary",
      loading = false,
      icon,
      size = "small",
      children,
      className = "",
      disabled,
      type = "button",
      title,
      ...props
    },
    ref,
  ) {
    const control = (
      <ShadcnButton
        {...props}
        ref={ref}
        type={type}
        variant={
          variant === "primary"
            ? "default"
            : variant === "danger"
              ? "destructive"
              : variant === "quiet"
                ? "ghost"
                : "outline"
        }
        size={size === "small" ? "sm" : size === "large" ? "lg" : "default"}
        className={`ui-button ui-button--${variant} ui-button--${size} ${className}`}
        disabled={disabled || loading}
        aria-busy={loading || undefined}
      >
        {loading ? (
          <LoaderCircle className="ui-spinner" size={16} aria-hidden="true" />
        ) : (
          icon
        )}
        {children}
      </ShadcnButton>
    );
    return title ? <Tooltip content={title}>{control}</Tooltip> : control;
  },
);
export interface IconButtonProps extends Omit<ButtonProps, "children"> {
  label: string;
  children: ReactNode;
}
/** 图标动作始终提供可访问名称与悬停说明。 */
export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(
  function IconButton({ label, className = "", children, ...props }, ref) {
    return (
      <Tooltip content={label}>
        <Button
          {...props}
          ref={ref}
          className={`ui-icon-button ${className}`}
          aria-label={label}
        >
          {children}
        </Button>
      </Tooltip>
    );
  },
);
