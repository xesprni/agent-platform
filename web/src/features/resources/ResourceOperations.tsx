import { Reference } from "../../components/DebugMode";
/** 固定资源的辅助阅读与启停确认；不触碰编辑页尚未保存的草稿。 */
import {
  Button,
  Feedback,
  Field,
  JsonView,
  Select,
  Status,
} from "../../components/ui";
import { useEffect, useRef, useState } from "react";
import { FlaskConical, History } from "lucide-react";
import { ActionMenu } from "../../components/ActionMenu";
import { Drawer } from "../../components/overlay/Drawer";
import { useMutation } from "../../hooks/useRequest";
import { ResourceDeleteAction } from "../resource-management/ResourceDeleteAction";
import { resourceLabels } from "./types";
import { resourceApi } from "./api";
import { ResourceHistory } from "./ResourceHistory";
import type { Asset, ResourceKind } from "./types";

export function ResourceOperations({
  kind,
  asset,
  editable,
  onHistory,
  reload = async () => undefined,
  presentation = "menu",
}: {
  kind: ResourceKind;
  asset: Asset;
  editable: boolean;
  reload?: () => Promise<void>;
  onHistory?: () => void;
  presentation?: "menu" | "inline";
}) {
  const [view, setView] = useState<"history" | "test">();
  return (
    <>
      <ActionMenu
        presentation={presentation}
        contextLabel={asset.name}
        items={[
          {
            id: "history",
            label: "版本历史",
            icon: <History size={16} />,
            group: "inspect",
            onSelect: () => (onHistory ? onHistory() : setView("history")),
          },
          ...(kind !== "skills"
            ? [
                {
                  id: "test",
                  icon: <FlaskConical size={16} />,
                  group: "inspect",
                  label: kind === "mcp-connections" ? "发现与测试" : "测试连接",
                  disabled: !editable || Boolean(asset.deleted_at),
                  onSelect: () => setView("test"),
                },
              ]
            : []),
        ]}
      />
      <ResourceDeleteAction
        kind={kind}
        label={resourceLabels[kind]}
        target={{ ...asset, version: `r${asset.revision}` }}
        allowed={editable}
        remove={(reason) => resourceApi.remove(kind, asset, reason)}
        read={() => resourceApi.detail(kind, asset.id)}
        reload={reload}
      />
      <Drawer
        open={view === "history" || view === "test"}
        title={`${asset.name} · ${view === "history" ? "版本历史" : "测试结果"}`}
        size="large"
        contextKey={`${kind}:${asset.id}:${asset.revision}:${view}`}
        onClose={() => setView(undefined)}
      >
        {view === "history" && (
          <ResourceHistory kind={kind} assetId={asset.id} name={asset.name} />
        )}
        {view === "test" && kind === "mcp-connections" && (
          <ResourceTest kind={kind} asset={asset} />
        )}
        {view === "test" && kind === "model-connections" && (
          <ModelTest asset={asset} />
        )}
      </Drawer>
    </>
  );
}

function ResourceTest({ kind, asset }: { kind: ResourceKind; asset: Asset }) {
  const mutation = useMutation();
  const [result, setResult] = useState<unknown>();
  const active = useRef(false);
  const controller = useRef<AbortController>();
  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
      controller.current?.abort();
    };
  }, []);
  return (
    <>
      <p className="muted">
        固定对象 <Reference value={asset.id} /> · r{asset.revision}
        ，仅测试已保存配置。
      </p>
      <Button
        disabled={mutation.pending}
        onClick={() =>
          void mutation.run(async () => {
            controller.current = new AbortController();
            const receipt = await resourceApi.test(
              kind,
              asset.id,
              controller.current.signal,
            );
            if (active.current) setResult(receipt);
          }, "服务端测试已返回。")
        }
      >
        {mutation.pending ? "正在测试…" : "开始测试"}
      </Button>
      <Feedback {...mutation} />
      {result !== undefined && <JsonView value={result} />}
    </>
  );
}

function ModelTest({ asset }: { asset: Asset }) {
  const ids = asset.model_ids ?? [];
  const [model, setModel] = useState(ids[0] ?? "");
  const [testedModel, setTestedModel] = useState("");
  const [receipt, setReceipt] =
    useState<Awaited<ReturnType<typeof resourceApi.probeModel>>>();
  const controller = useRef<AbortController>();
  const mutation = useMutation();
  useEffect(() => () => controller.current?.abort(), []);
  return (
    <div className="form-stack">
      <p className="muted">
        {asset.name} · r{asset.revision}
        。测试会向已保存的端点发送一次简短推理请求，按厂商规则计费。
      </p>
      <Field label="测试模型">
        <Select
          value={model}
          disabled={mutation.pending || !ids.length}
          onChange={(event) => {
            setModel(event.target.value);
            setReceipt(undefined);
          }}
        >
          {!ids.length && <option value="">尚未配置模型</option>}
          {ids.map((id) => (
            <option key={id} value={id}>
              {id}
            </option>
          ))}
        </Select>
      </Field>
      <div>
        <Button
          disabled={mutation.pending || !model}
          onClick={() =>
            void mutation.run(async () => {
              setReceipt(undefined);
              setTestedModel(model);
              controller.current = new AbortController();
              const result = await resourceApi.probeModel(
                asset.id,
                model,
                controller.current.signal,
              );
              if (!controller.current.signal.aborted) setReceipt(result);
            }, "")
          }
        >
          {mutation.pending ? "正在测试…" : "开始测试"}
        </Button>
      </div>
      {mutation.pending && <p role="status">等待模型响应…</p>}
      {mutation.error && testedModel === model && (
        <>
          <Status value="FAILED" label="连接测试失败" />
          <Feedback placement="inline" error={mutation.error} />
        </>
      )}
      {receipt && (
        <div role="status" className="model-test-receipt">
          <Status value={receipt.status} label="模型调用成功" />
          <span>{receipt.model_id}</span>
          <span>耗时 {receipt.latency_ms} ms</span>
        </div>
      )}
    </div>
  );
}
