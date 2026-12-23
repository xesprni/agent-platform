/** 汇总策略编辑器的未应用输入；局部切换复用确认，路由只由详情容器保护一次。 */
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { ConfirmationDialog } from "../../components/overlay/ConfirmationDialog";
import { JsonEditor, type JsonEditorProps } from "../../components/json";

interface DraftInputContext {
  dirty: boolean;
  blocking: boolean;
  report: (
    id: string,
    dirty: boolean,
    blocking?: boolean,
    scope?: string,
  ) => void;
  protect: (action: () => void, scope?: string) => void;
}
const Context = createContext<DraftInputContext>({
  dirty: false,
  blocking: false,
  report: () => undefined,
  protect: (action) => action(),
});

export function PolicyDraftInputs({
  children,
  navigationKey,
}: {
  children: ReactNode;
  navigationKey?: string;
}) {
  const sources = useRef(
    new Map<string, { blocking: boolean; scope?: string }>(),
  );
  const [dirty, setDirty] = useState(false);
  const [blocking, setBlocking] = useState(false);
  const [transition, setTransition] = useState<{
    action: () => void;
    navigationKey?: string;
  } | null>(null);
  const report = useCallback(
    (id: string, value: boolean, blocks = true, scope?: string) => {
      if (value) sources.current.set(id, { blocking: blocks, scope });
      else sources.current.delete(id);
      setDirty(sources.current.size > 0);
      setBlocking(
        [...sources.current.values()].some((source) => source.blocking),
      );
    },
    [],
  );
  const protect = useCallback(
    (action: () => void, scope?: string) => {
      if (
        [...sources.current.values()].some(
          (source) => scope === undefined || source.scope === scope,
        )
      )
        setTransition({ action, navigationKey });
      else action();
    },
    [navigationKey],
  );
  useEffect(() => setTransition(null), [navigationKey]);
  const value = useMemo(
    () => ({ dirty, blocking, report, protect }),
    [dirty, blocking, report, protect],
  );
  return (
    <Context.Provider value={value}>
      {children}
      <ConfirmationDialog
        open={transition !== null && transition.navigationKey === navigationKey}
        contextKey={`policy-local-input:${navigationKey ?? "default"}`}
        title="放弃未应用的输入？"
        description="切换会丢弃当前区域尚未应用的 JSON 或字段输入，已应用到草稿的内容会保留。"
        confirmLabel="放弃输入并切换"
        cancelLabel="继续编辑"
        tone="danger"
        onClose={() => setTransition(null)}
        onConfirm={async () => {
          if (transition?.navigationKey !== navigationKey)
            throw new Error("工作视图已变化，请重新选择模式。");
          transition?.action();
        }}
      />
    </Context.Provider>
  );
}

/** 工作视图互相保留实例；组内切模式仅保护即将卸载的输入，全部 dirty 仍汇入唯一页级 Guard。 */
export function PolicyDraftInputScope({
  scope,
  children,
}: {
  scope: string;
  children: ReactNode;
}) {
  const parent = useContext(Context);
  const parentReport = parent.report;
  const parentProtect = parent.protect;
  const report = useCallback(
    (id: string, dirty: boolean, blocking = true) =>
      parentReport(id, dirty, blocking, scope),
    [parentReport, scope],
  );
  const protect = useCallback(
    (action: () => void) => parentProtect(action, scope),
    [parentProtect, scope],
  );
  const { dirty, blocking } = parent;
  const value = useMemo(
    () => ({ dirty, blocking, report, protect }),
    [dirty, blocking, report, protect],
  );
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

export function usePolicyDraftInputs(): DraftInputContext {
  return useContext(Context);
}

/** 本地新增字段、选择或 JSON 的缓冲区随宿主卸载解除，不混入保存正文。 */
export function usePolicyInput(
  dirty: boolean,
  blocking = true,
): (value: boolean) => void {
  const id = useId();
  const { report } = usePolicyDraftInputs();
  const reportDirty = useCallback(
    (value: boolean) => report(id, value, blocking),
    [id, report, blocking],
  );
  useEffect(() => {
    reportDirty(dirty);
  }, [dirty, reportDirty]);
  useEffect(() => () => reportDirty(false), [reportDirty]);
  return reportDirty;
}

/** 只汇总原文 dirty；业务拒绝值与异常交共享编辑器统一反馈，避免误报应用成功。 */
export function PolicyJsonEditor(props: JsonEditorProps) {
  const id = useId();
  const { report } = usePolicyDraftInputs();
  const [rawDirty, setRawDirty] = useState(false);
  const onDirtyChange = useRef(props.onDirtyChange);
  onDirtyChange.current = props.onDirtyChange;
  useEffect(() => {
    report(id, rawDirty);
    onDirtyChange.current?.(rawDirty);
  }, [id, report, rawDirty]);
  useEffect(
    () => () => {
      report(id, false);
      onDirtyChange.current?.(false);
    },
    [id, report],
  );
  return (
    <JsonEditor
      {...props}
      onDirtyChange={setRawDirty}
      onApply={(value) => props.onApply(value)}
    />
  );
}
