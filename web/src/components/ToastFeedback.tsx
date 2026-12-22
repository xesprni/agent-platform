/** 错误源拥有提示周期：清错、失活或卸载即移除过期提示及其重试闭包。 */
import { useEffect, useId, useRef } from "react";
import { ToastProvider, useToast } from "./Toast";
import { useOverlayActivity } from "./overlay/ModalSurface";

export interface ToastFeedbackProps {
  error?: string;
  retry?: () => void | Promise<void>;
  retryDisabled?: boolean;
}
function ActiveToastFeedback({
  error,
  retry,
  retryDisabled,
}: ToastFeedbackProps) {
  const toast = useToast();
  const active = useOverlayActivity();
  const id = useId();
  const retryRef = useRef(retry);
  retryRef.current = retry;
  const ownerActive = useRef(false);
  const hasRetry = Boolean(retry);
  useEffect(() => {
    const key = `feedback:${id}`;
    ownerActive.current = Boolean(error && active);
    if (error && active) {
      toast.notify({
        key,
        message: error,
        variant: "error",
        durationMs: null,
        action: hasRetry
          ? {
              label: "重试",
              disabled: retryDisabled,
              onClick: () =>
                ownerActive.current ? retryRef.current?.() : undefined,
            }
          : undefined,
      });
    }
    return () => {
      ownerActive.current = false;
      toast.dismiss(key);
    };
  }, [active, error, hasRetry, id, retryDisabled, toast]);
  return null;
}

/** 独立挂载的共享组件也必须可观察错误，不能让缺省no-op丢弃失败。 */
export function ToastFeedback(props: ToastFeedbackProps) {
  const toast = useToast();
  if (!toast.available && !props.error) return null;
  return toast.available ? (
    <ActiveToastFeedback {...props} />
  ) : (
    <ToastProvider>
      <ActiveToastFeedback {...props} />
    </ToastProvider>
  );
}
