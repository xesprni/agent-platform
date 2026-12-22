/** 可编辑策略画布的 JDM 适配层。仅在可编辑画布真正挂载时加载 JDM 与 WASM 依赖。 */
import {
  createContext,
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
const NodeDisplayContext = createContext<PolicyBundle | null>(null);
/** JDM 1.52.0 的 renderNode.selected 来自真实 ReactFlow 选择状态，不猜测不存在的 onNodeClick API。 */
function BusinessNode(
  props: MinimalNodeProps & {
    specification: MinimalNodeSpecification;
    kind: PolicyNode["kind"];
  },
) {
  const select = useContext(SelectionContext);
  useEffect(() => {
    if (props.selected) select(props.id);
  }, [props.selected, props.id, select]);
  const definition = definitions.find((item) => item.kind === props.kind);
  const bundle = useContext(NodeDisplayContext);
  const display = bundle?.graph.nodes.find((node) => node.id === props.id);
  const summary =
    display && bundle ? workflowNodeSummary(display, bundle) : undefined;
  return (
    <GraphNode
      {...props}
      name={display?.config.display_name || props.id}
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
        {summary?.label ?? props.specification.displayName}
      </div>
      {summary && <div className="node-description">{summary.detail}</div>}
      {display?.config.branch && (
        <div className="node-description">
          {display.config.branch.cases.length} 个条件，取首个匹配项
          <div>未命中时走「{display.config.branch.default_case.label}」</div>
        </div>
      )}
      {display?.config.merge && (
        <div className="node-description">
          {display.config.merge.branch_ref
            ? `汇合 ${display.config.merge.branch_ref}`
            : "待选择分支"}
        </div>
      )}
    </GraphNode>
  );
}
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
    renderNode: (props) => <BusinessNode {...props} kind={def.kind} />,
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
  const customNodes = useMemo(() => createSpecifications(nodesRef), [nodesRef]);
  const select = useCallback(
    (id: string) => onNodeSelected(id),
    [onNodeSelected],
  );
  return (
    <SelectionContext.Provider value={select}>
      <NodeDisplayContext.Provider value={bundle}>
        <JdmConfigProvider theme={jdmTheme}>
          <DecisionGraph
            ref={editorRef}
            value={value}
            customNodes={customNodes}
            components={[]}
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
