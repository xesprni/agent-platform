/** 异步敏感动作绑定发起时的组件和身份世代；验证迟到不能借新身份继续写旧对象。 */
import { useCallback, useLayoutEffect, useRef } from "react";
import { api } from "../../api/client";

interface OperationScope {
  instance: number;
  identity: number;
}

export function useOperationScope() {
  const instance = useRef(0);
  const active = useRef(true);
  useLayoutEffect(() => {
    instance.current += 1;
    active.current = true;
    return () => {
      active.current = false;
      instance.current += 1;
    };
  }, []);
  const capture = useCallback(
    (): OperationScope => ({
      instance: instance.current,
      identity: api.identityGeneration,
    }),
    [],
  );
  const isMounted = useCallback(
    (scope: OperationScope): boolean =>
      active.current && instance.current === scope.instance,
    [],
  );
  const assertCurrent = useCallback(
    (scope: OperationScope): void => {
      // 同身份刷新也保守终止迟到动作；用户可在新世代显式重新验证，不能自动重发。
      if (!isMounted(scope) || api.identityGeneration !== scope.identity)
        throw new Error("操作上下文已变化，请重新核验身份与对象。");
    },
    [isMounted],
  );
  return { capture, isMounted, assertCurrent };
}
