/** 等待表面自身的退场动效；无动效时同步完成，重开或卸载时可取消完成回调。 */
export function afterExitTransition(
  surface: HTMLElement | null,
  onFinish: () => void,
): (() => void) | undefined {
  const animations = surface?.getAnimations?.() ?? [];
  if (!animations.length) {
    onFinish();
    return;
  }
  let current = true;
  void Promise.allSettled(
    animations.map((animation) => animation.finished),
  ).then(() => {
    if (current) onFinish();
  });
  return () => {
    current = false;
  };
}
