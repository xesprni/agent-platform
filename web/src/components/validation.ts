/** 站内校验阻止原生气泡后，共享一次提交的首个错误焦点。 */
const pendingForms = new WeakSet<HTMLFormElement | Document>();

/** 等待 Disclosure 展开完成再聚焦；同批 invalid 不互相覆盖焦点。 */
export function focusInvalidControl(
  source: HTMLInputElement | HTMLTextAreaElement,
  target: HTMLElement = source,
): void {
  const scope = source.form ?? source.ownerDocument;
  if (pendingForms.has(scope)) return;
  pendingForms.add(scope);
  queueMicrotask(() => {
    pendingForms.delete(scope);
    if (
      source.willValidate &&
      !source.validity.valid &&
      target.isConnected &&
      !target.matches(":disabled") &&
      !target.closest('[hidden], [inert], [aria-hidden="true"]')
    )
      target.focus();
  });
}
