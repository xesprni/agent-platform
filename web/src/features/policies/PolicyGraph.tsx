/** 可编辑策略画布的 JDM 适配层。仅在可编辑画布真正挂载时加载 JDM 与 WASM 依赖。 */
import {
  createContext,
  memo,
  useCallback,
  useContext,
  useEffect,
  useMemo,
} from "react";
import {
  DecisionGraph,
  GraphNode,
  JdmConfigProvider,
  type CustomNodeSpecification,
  type DecisionGraphRef,
  type DecisionGraphType,
  type MinimalNodeProps,
  type MinimalNodeSpecification,
} from "@gorules/jdm-editor";
import {
  BookOpen,
  Database,
  Sparkles,
  Braces,
  GitBranch,
  GitMerge,
  Split,
  Layers,
  LogIn,
  LogOut,
} from "lucide-react";
import type { MutableRefObject } from "react";
import type { PolicyBundle, PolicyNode } from "../../api/contracts";
import { nextNodeId } from "./editors/nodeIdentity";
import { initialControlConfig } from "./branching/draft";
import { workflowNodeSummary } from "./workflow/nodePresentation";
import { useJdmTheme } from "./useJdmTheme";
import "@gorules/jdm-editor/dist/style.css";

const definitions = [
  { kind: "knowledge", name: "知识库检索", icon: <BookOpen size={16} /> },
  { kind: "context", name: "上下文", icon: <LogIn size={16} /> },
  { kind: "data", name: "数据操作", icon: <Database size={16} /> },
  { kind: "feature", name: "特征", icon: <Braces size={16} /> },
  {
    kind: "policy",
    name: "组合节点 / 子 Workflow",
    icon: <GitBranch size={16} />,
  },
  { kind: "tool", name: "工具调用", icon: <Braces size={16} /> },
  { kind: "agent", name: "Agent", icon: <Sparkles size={16} /> },
  { kind: "llm", name: "LLM 模型", icon: <Sparkles size={16} /> },
  { kind: "ruleset", name: "规则集", icon: <GitBranch size={16} /> },
  { kind: "branch", name: "条件分支", icon: <Split size={16} /> },
  { kind: "merge", name: "分支汇合", icon: <GitMerge size={16} /> },
  { kind: "aggregate", name: "聚合", icon: <Layers size={16} /> },
  { kind: "output", name: "输出", icon: <LogOut size={16} /> },
] satisfies { kind: PolicyNode["kind"]; name: string; icon: React.ReactNode }[];
const SelectionContext = createContext<(id: string) => void>(() => undefined);
const EMPTY_COMPONENTS: never[] = [];
function nodeDisplay(node: PolicyNode, bundle: PolicyBundle) {
  const summary = workflowNodeSummary(node, bundle);
  const { branch, merge, display_name } = node.config;
  return {
    displayName: display_name,
    label: summary?.label,
    detail: summary?.detail,
    caseCount: branch?.cases.length,
    fallback: branch?.default_case.label,
    mergeLabel: merge
      ? merge.branch_ref
        ? "汇合 " + merge.branch_ref
        : "待选择分支"
      : undefined,
  };
}
type Display = ReturnType<typeof nodeDisplay>;
const NodeDisplayContext = createContext<ReadonlyMap<string, Display>>(
  new Map(),
);
type BusinessNodeProps = MinimalNodeProps & {
  specification: MinimalNodeSpecification;
  kind: PolicyNode["kind"];
};

/** 仅薄适配层消费索引，摘要以标量传入，其他节点变化不重绘 GraphNode。 */
function NodeDisplay(props: BusinessNodeProps) {
  const display = useContext(NodeDisplayContext).get(props.id);
  return <BusinessNode {...props} {...display} />;
}

const BusinessNode = memo(function BusinessNode({
  displayName,
  label,
  detail,
  caseCount,
  fallback,
  mergeLabel,
  ...props
}: BusinessNodeProps & Partial<Display>) {
  const select = useContext(SelectionContext);
  useEffect(() => {
    if (props.selected) select(props.id);
  }, [props.selected, props.id, select]);
  const definition = definitions.find((item) => item.kind === props.kind);
  return (
    <GraphNode
      {...props}
      name={displayName || props.id}
      isSelected={props.selected}
      icon={definition?.icon}
      handleLeft={definition?.kind !== "context"}
      handleRight={
        definition?.kind === "branch"
          ? { isConnectable: false }
          : definition?.kind !== "output"
      }
    >
      <div className="node-description">
        {label ?? props.specification.displayName}
      </div>
      {detail && <div className="node-description">{detail}</div>}
      {caseCount !== undefined && (
        <div className="node-description">
          {caseCount} 个条件，取首个匹配项
          <div>未命中时走「{fallback}」</div>
        </div>
      )}
      {mergeLabel && <div className="node-description">{mergeLabel}</div>}
    </GraphNode>
  );
});
function createSpecifications(nodes: {
  current: PolicyNode[];
}): CustomNodeSpecification<object, string>[] {
  return definitions.map((def) => ({
    kind: def.kind,
    displayName: def.name,
    group: "Workflow 执行节点",
    onNodeAdd: async (node) => ({
      ...node,
      id: nextNodeId(def.kind, nodes.current),
    }),
    icon: def.icon,
    generateNode: () => ({
      name: def.name,
      config: {
        config: initialControlConfig(def.kind),
        bindings: def.kind === "knowledge" ? { query: "request.question" } : {},
      },
    }),
    renderNode: (props) => <NodeDisplay {...props} kind={def.kind} />,
  }));
}

/** 可编辑 JDM 画布的最小输入契约；业务草稿和选择状态仍由宿主画布持有。 */
export interface PolicyGraphProps {
  bundle: PolicyBundle;
  value: DecisionGraphType;
  disabled: boolean;
  nodesRef: MutableRefObject<PolicyNode[]>;
  editorRef: MutableRefObject<DecisionGraphRef | null>;
  onNodeSelected: (id: string) => void;
  onChange: (next: DecisionGraphType) => void;
  onError: (message: string) => void;
}

export default function PolicyGraph({
  bundle,
  value,
  disabled,
  nodesRef,
  editorRef,
  onNodeSelected,
  onChange,
  onError,
}: PolicyGraphProps) {
  const jdmTheme = useJdmTheme();
  const displays = useMemo(
    () =>
      new Map(
        bundle.graph.nodes.map((node) => [node.id, nodeDisplay(node, bundle)]),
      ),
    [bundle],
  );
  const customNodes = useMemo(() => createSpecifications(nodesRef), [nodesRef]);
  const select = useCallback(
    (id: string) => onNodeSelected(id),
    [onNodeSelected],
  );
  return (
    <SelectionContext.Provider value={select}>
      <NodeDisplayContext.Provider value={displays}>
        <JdmConfigProvider theme={jdmTheme}>
          <DecisionGraph
            ref={editorRef}
            value={value}
            customNodes={customNodes}
            components={EMPTY_COMPONENTS}
            hideLeftToolbar
            disabled={disabled}
            onChange={(next) => {
              onChange(next);
              onError("");
            }}
          />
        </JdmConfigProvider>
      </NodeDisplayContext.Provider>
    </SelectionContext.Provider>
  );
}
