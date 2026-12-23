import { OverlayPresence } from "../../components/overlay/OverlayPresence";
/** 真实 JDM 业务画布；领域草稿由父级持有，本地仅保存选择、布局等视图状态。 */
import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";
import type { DecisionGraphRef, DecisionGraphType } from "@gorules/jdm-editor";
import { Cable, FileJson, Radio, ShieldCheck } from "lucide-react";
import {
  Button,
  ActionMenu,
  Select,
  Feedback,
  Drawer,
} from "../../components/ui";
import { type PolicyBundle, type PolicyNode } from "../../api/contracts";
import {
  GraphViewDefaults,
  bindingDependencies,
  fromEditorGraph,
  sameGraphStructure,
  toEditorGraph,
} from "./graphAdapter";
import { nextNodeId } from "./editors/nodeIdentity";
import "./editors/editors.css";
import { initialControlConfig, withControlVersion } from "./branching/draft";
import "./branching/branching.css";
import { PolicyDependenciesDrawer } from "./PolicyDependenciesDrawer";
import { usePolicyDraftInputs } from "./PolicyDraftInputs";
import { WorkflowComposition } from "./workflow/WorkflowComposition";
import { workflowNodeLabel } from "./workflow/nodePresentation";
import { WorkflowNodeToolbar } from "./workflow/WorkflowNodeToolbar";
import type { WorkflowNodePreset } from "./workflow/nodeCatalog";
import {
  appendConnectionNode,
  intelligentNodeConfig,
} from "./workflow/resourceNodes";

const PolicyGraph = lazy(() => import("./PolicyGraph"));

const NodeInspector = lazy(() =>
  import("./editors/NodeInspector").then((module) => ({
    default: module.NodeInspector,
  })),
);
const AdvancedDependencies = lazy(() =>
  import("./AdvancedDependencies").then((module) => ({
    default: module.AdvancedDependencies,
  })),
);
const KafkaInputsEditor = lazy(() =>
  import("./kafka-inputs/KafkaInputsEditor").then((module) => ({
    default: module.KafkaInputsEditor,
  })),
);
const PolicyFallbackEditor = lazy(() =>
  import("./fallback/PolicyFallbackEditor").then((module) => ({
    default: module.PolicyFallbackEditor,
  })),
);
const WorkflowNodeLibrary = lazy(() =>
  import("./workflow/WorkflowNodeLibrary").then((module) => ({
    default: module.WorkflowNodeLibrary,
  })),
);
const WorkflowConnectionPicker = lazy(() =>
  import("./workflow/WorkflowConnectionPicker").then((module) => ({
    default: module.WorkflowConnectionPicker,
  })),
);

function CanvasSkeleton() {
  return (
    <div
      className="policy-canvas-skeleton"
      role="status"
      aria-label="策略画布加载中"
    >
      <span className="skeleton-bar" />
      <span className="skeleton-bar skeleton-bar--short" />
      <span className="skeleton-card" />
    </div>
  );
}

function ReadOnlyPolicyGraph({ bundle }: { bundle: PolicyBundle }) {
  return (
    <div className="policy-canvas-readonly" aria-label="策略画布（只读）">
      <p className="muted">当前版本只读，画布编辑器未加载。</p>
      <ol aria-label="策略节点">
        {bundle.graph.nodes.map((node) => (
          <li key={node.id}>
            <strong>{node.config.display_name || node.id}</strong>
            <span>{node.kind}</span>
          </li>
        ))}
      </ol>
    </div>
  );
}

export default function PolicyCanvas({
  bundle,
  onChange,
  disabled,
  changeId,
  policyId,
  validationError,
}: {
  changeId?: string;
  policyId?: string;
  validationError?: string;
  bundle: PolicyBundle;
  onChange: (bundle: PolicyBundle) => void;
  disabled: boolean;
}) {
  const { protect } = usePolicyDraftInputs();
  const [kafkaOpen, setKafkaOpen] = useState(false);
  const [kafkaVisited, setKafkaVisited] = useState(false);
  const [fallbackOpen, setFallbackOpen] = useState(false);
  const [fallbackVisited, setFallbackVisited] = useState(false);
  const openKafka = () => {
    setKafkaVisited(true);
    setKafkaOpen(true);
  };
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [dependenciesOpen, setDependenciesOpen] = useState(false);
  const nodesRef = useRef(bundle.graph.nodes);
  useEffect(() => {
    nodesRef.current = bundle.graph.nodes;
  }, [bundle.graph.nodes]);
  // 坐标是 JDM 视图状态。领域变化重建时按节点 id 回填最近位置。
  const layout = useRef<DecisionGraphType>();
  const graph = useMemo(
    () => toEditorGraph(bundle.graph, layout.current),
    [bundle.graph],
  );
  const editor = useRef<DecisionGraphRef>(null);
  const [selectedId, setSelectedId] = useState(bundle.graph.nodes[0]?.id ?? "");
  const [error, setError] = useState("");
  const [libraryOpen, setLibraryOpen] = useState(false);
  const [connectionCategory, setConnectionCategory] = useState<
    "database" | "http" | null
  >(null);
  // 仅记录新建时的入口，用于引导第一步，不写入流程定义。
  const [created, setCreated] = useState<{
    id: string;
    preset: WorkflowNodePreset;
  }>();
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const inspectorId = useId();
  const selected = bundle.graph.nodes.find((node) => node.id === selectedId);
  const dependencies = useMemo(
    () => bindingDependencies(bundle.graph),
    [bundle.graph],
  );
  const selectFromGraph = useCallback(
    (id: string) => {
      protect(() => {
        setSelectedId(id);
        setInspectorOpen(true);
      });
    },
    [protect],
  );
  const locateDependency = (id: string) => {
    protect(() => {
      setSelectedId(id);
      setInspectorOpen(true);
      setDependenciesOpen(false);
      // 真实画布选择也须等用户确认，取消时不能只保住属性区而切换画布节点。
      editor.current?.triggerNodeSelect(id, "only");
    });
  };
  const cannotAddNode =
    disabled || bundle.graph.nodes.length >= GraphViewDefaults.maxNodes;
  const addNode = (preset: WorkflowNodePreset) => {
    if (cannotAddNode) return;
    if (preset === "database" || preset === "http") {
      setLibraryOpen(false);
      setConnectionCategory(preset);
      return;
    }
    const kind =
      preset === "skill" ? "llm" : preset === "mcp" ? "agent" : preset;
    const id = nextNodeId(kind, bundle.graph.nodes);
    const node: PolicyNode = {
      id,
      kind,
      config: {
        ...initialControlConfig(kind),
        ...(preset === "skill" || preset === "mcp"
          ? intelligentNodeConfig(preset)
          : {}),
        ...(["tool", "agent"].includes(kind)
          ? { output_schema: { type: "object" } }
          : {}),
      },
      bindings: kind === "knowledge" ? { query: "request.question" } : {},
    };
    protect(() => {
      setSelectedId(id);
      setInspectorOpen(true);
      setLibraryOpen(false);
      setCreated({ id, preset });
      onChange({
        ...bundle,
        graph: withControlVersion({
          ...bundle.graph,
          nodes: [...bundle.graph.nodes, node],
        }),
      });
    });
  };
  return (
    <div className="policy-canvas-workspace">
      <WorkflowComposition
        policyId={policyId}
        bundle={bundle}
        disabled={disabled}
        onChange={onChange}
      >
        <Button
          variant="quiet"
          aria-haspopup="dialog"
          aria-expanded={dependenciesOpen}
          aria-label={`数据依赖 · ${dependencies.length} 组`}
          onClick={() => setDependenciesOpen(true)}
        >
          <Cable size={14} aria-hidden="true" />
          数据依赖{" "}
          <span className="workflow-tool-count">{dependencies.length}</span>
        </Button>
        <ActionMenu
          label="流程设置"
          triggerVariant="label"
          items={[
            {
              id: "kafka",
              label: "Kafka 消息输入",
              description: "将消息映射为流程输入",
              icon: <Radio />,
              onSelect: openKafka,
            },
            {
              id: "fallback",
              label: bundle.fallback ? "执行兜底 · 已配置" : "执行兜底",
              description: "失败或超时的返回结果",
              icon: <ShieldCheck />,
              onSelect: () => {
                setFallbackVisited(true);
                setFallbackOpen(true);
              },
            },
            {
              id: "dependencies",
              label: "高级依赖包配置",
              description: "修改连接与操作定义",
              icon: <FileJson />,
              group: "advanced",
              disabled,
              onSelect: () => setAdvancedOpen(true),
            },
          ]}
        />
      </WorkflowComposition>
      <WorkflowNodeToolbar
        cannotAddNode={cannotAddNode}
        onOpenLibrary={() => protect(() => setLibraryOpen(true))}
        onAdd={addNode}
        inspectorId={inspectorId}
        inspectorOpen={inspectorOpen}
        onToggleInspector={() => setInspectorOpen((open) => !open)}
      />
      {libraryOpen && (
        <Suspense fallback={<p role="status">正在加载节点库…</p>}>
          <WorkflowNodeLibrary
            open
            disabled={disabled}
            onClose={() => setLibraryOpen(false)}
            onAdd={addNode}
          />
        </Suspense>
      )}
      {connectionCategory && (
        <Suspense fallback={<p role="status">正在加载资源选择器…</p>}>
          <WorkflowConnectionPicker
            category={connectionCategory}
            onClose={() => setConnectionCategory(null)}
            onSelect={(connection) => {
              protect(() => {
                if (
                  disabled ||
                  bundle.graph.nodes.length >= GraphViewDefaults.maxNodes
                )
                  return;
                try {
                  const next = appendConnectionNode(bundle, connection);
                  onChange(next.bundle);
                  setCreated({ id: next.id, preset: connectionCategory });
                  setSelectedId(next.id);
                  setInspectorOpen(true);
                  setConnectionCategory(null);
                  setError("");
                } catch (cause) {
                  setError(
                    cause instanceof Error ? cause.message : "资源节点创建失败",
                  );
                }
              });
            }}
          />
        </Suspense>
      )}
      <Feedback error={error} />
      <div
        className={`canvas-layout${inspectorOpen ? " with-inspector" : ""}${
          inspectorOpen && selected?.kind === "ruleset"
            ? " with-ruleset-inspector"
            : ""
        }`}
      >
        <div className="canvas policy-business-canvas">
          {disabled ? (
            <ReadOnlyPolicyGraph bundle={bundle} />
          ) : (
            <Suspense fallback={<CanvasSkeleton />}>
              <PolicyGraph
                bundle={bundle}
                value={graph}
                disabled={false}
                nodesRef={nodesRef}
                editorRef={editor}
                onNodeSelected={selectFromGraph}
                onChange={(next) => {
                  layout.current = next;
                  if (sameGraphStructure(next, graph)) return;
                  try {
                    const domain = fromEditorGraph(next, bundle.graph);
                    if (JSON.stringify(domain) !== JSON.stringify(bundle.graph))
                      onChange({ ...bundle, graph: domain });
                    setError("");
                  } catch (cause) {
                    setError(
                      cause instanceof Error ? cause.message : "节点不合法",
                    );
                  }
                }}
                onError={setError}
              />
            </Suspense>
          )}
        </div>
        <aside id={inspectorId} className="inspector" hidden={!inspectorOpen}>
          <div className="inspector-header">
            <h3>节点配置</h3>
            {selected?.kind === "ruleset" ? (
              <span className="inspector-node-name">
                {selected.config.display_name || selected.id}
              </span>
            ) : (
              <Select
                aria-label="当前节点"
                value={selected?.id ?? ""}
                onChange={(event) => {
                  const id = event.target.value;
                  protect(() => {
                    setSelectedId(id);
                    if (id) editor.current?.triggerNodeSelect(id, "only");
                  });
                }}
              >
                <option value="">选择节点</option>
                {bundle.graph.nodes.map((node) => (
                  <option key={node.id} value={node.id}>
                    {node.config.display_name
                      ? `${node.config.display_name} (${node.id})`
                      : node.id}{" "}
                    ·{" "}
                    {created?.id === node.id && created.preset === "skill"
                      ? "Skill 任务"
                      : workflowNodeLabel(node, bundle)}
                  </option>
                ))}
              </Select>
            )}
          </div>
          {selected && (
            <Suspense fallback={<p role="status">正在加载节点配置…</p>}>
              <NodeInspector
                preset={
                  created?.id === selected.id ? created.preset : undefined
                }
                onClose={() => setInspectorOpen(false)}
                key={selected.id}
                onKafkaInput={openKafka}
                onRenamed={setSelectedId}
                node={selected}
                bundle={bundle}
                disabled={disabled}
                onChange={(next) => {
                  if (!disabled) onChange(next);
                }}
              />
            </Suspense>
          )}
        </aside>
      </div>
      {!disabled && (
        <OverlayPresence>
          {advancedOpen && (
            <Suspense fallback={<p role="status">正在加载高级依赖配置…</p>}>
              <AdvancedDependencies
                bundle={bundle}
                onApply={onChange}
                onClose={() => setAdvancedOpen(false)}
              />
            </Suspense>
          )}
        </OverlayPresence>
      )}
      {kafkaVisited && (
        <Drawer
          open={kafkaOpen}
          title="Kafka 消息输入"
          size="large"
          keepMounted
          contextKey={`kafka-inputs:${changeId ?? "new"}`}
          onClose={() => setKafkaOpen(false)}
          description="将 Kafka 消息字段映射到 request，所有上下文节点共享这份输入。"
        >
          {changeId ? (
            <Suspense fallback={<p role="status">正在加载 Kafka 消息映射…</p>}>
              <KafkaInputsEditor
                key={changeId}
                changeId={changeId}
                bundle={bundle}
                onChange={onChange}
                disabled={disabled}
                active={kafkaOpen}
              />
            </Suspense>
          ) : (
            <p>请先保存流程草稿，再创建停用的触发器并配置消息映射。</p>
          )}
        </Drawer>
      )}
      {fallbackVisited && (
        <Drawer
          open={fallbackOpen}
          title="执行兜底"
          keepMounted
          contextKey={`policy-fallback:${changeId ?? "new"}`}
          onClose={() => setFallbackOpen(false)}
          description="兜底结果适用于整个流程，审核发布后生效。"
        >
          <Suspense fallback={<p role="status">正在加载执行兜底…</p>}>
            <PolicyFallbackEditor
              bundle={bundle}
              disabled={disabled}
              onChange={onChange}
              validationError={validationError}
            />
          </Suspense>
        </Drawer>
      )}
      <PolicyDependenciesDrawer
        open={dependenciesOpen}
        dependencies={dependencies}
        onClose={() => setDependenciesOpen(false)}
        onLocate={locateDependency}
      />
    </div>
  );
}
