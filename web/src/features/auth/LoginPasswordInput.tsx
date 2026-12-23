/** 登录密码只使用一个输入框，切换可见性时保留输入值及密码管理器的自动填充提示。 */
import { Eye, EyeOff } from "lucide-react";
import { IconButton } from "../../components/Button";
import { Input, type InputProps } from "../../components/controls";

interface LoginPasswordInputProps
  extends Pick<
    InputProps,
    "id" | "value" | "onChange" | "aria-invalid" | "aria-describedby"
  > {
  visible: boolean;
  onToggle: () => void;
}

export function LoginPasswordInput({
  visible,
  onToggle,
  ...inputProps
}: LoginPasswordInputProps) {
  const Icon = visible ? EyeOff : Eye;
  return (
    <div className="login-password-control">
      <Input
        {...inputProps}
        type={visible ? "text" : "password"}
        autoComplete="current-password"
        autoCapitalize="none"
        autoCorrect="off"
        spellCheck={false}
        required
      />
      <span className="login-password-control__action">
        <IconButton
          type="button"
          variant="quiet"
          size="large"
          label={visible ? "隐藏密码" : "显示密码"}
          aria-controls={inputProps.id}
          onClick={onToggle}
        >
          <Icon size={16} aria-hidden="true" />
        </IconButton>
      </span>
    </div>
  );
}
