/** 高级依赖先在辅助层校验，显式应用后才修改同一策略包草稿。 */
import { Button } from "../../components/ui";
import { useState } from "react";
import { z } from "zod";
import {
  connectionSnapshotSchema,
  operationSchema,
  type PolicyBundle,
} from "../../api/contracts";
import { Drawer } from "../../components/overlay/Drawer";
import { PolicyJsonEditor as JsonEditor } from "./PolicyDraftInputs";
import { usePolicyInput } from "./PolicyDraftInputs";
export function AdvancedDependencies({
  bundle,
  onApply,
  onClose,
}: {
  bundle: PolicyBundle;
  onApply: (bundle: PolicyBundle) => void;
  onClose: () => void;
}) {
  const [operations, setOperations] = useState(bundle.operations);
  const [connections, setConnections] = useState(bundle.connections);
  const [operationsDirty, setOperationsDirty] = useState(false);
  const [connectionsDirty, setConnectionsDirty] = useState(false);
  const rawDirty = operationsDirty || connectionsDirty;
  const dirty =
    rawDirty ||
    JSON.stringify(operations) !== JSON.stringify(bundle.operations) ||
    JSON.stringify(connections) !== JSON.stringify(bundle.connections);
  usePolicyInput(dirty);
  return (
    <Drawer
      open
      size="large"
      title="高级依赖包配置"
      dirty={dirty}
      onClose={onClose}
      description="仅编辑公开操作和非秘密连接快照；应用后还需保存草稿。"
      footer={
        <Button
          disabled={rawDirty}
          onClick={() => {
            onApply({ ...bundle, operations, connections });
            onClose();
          }}
        >
          应用到策略草稿
        </Button>
      }
    >
      <JsonEditor
        label="operations"
        value={operations}
        onDirtyChange={setOperationsDirty}
        onApply={(value) =>
          setOperations(z.record(z.string(), operationSchema).parse(value))
        }
      />
      <JsonEditor
        label="connections（非秘密快照）"
        value={connections}
        onDirtyChange={setConnectionsDirty}
        onApply={(value) => {
          setConnections(z.record(z.string(), connectionSnapshotSchema).parse(value));
        }}
      />
      {rawDirty && (
        <p className="muted">请先应用各编辑框中的 JSON，再应用到策略草稿。</p>
      )}
    </Drawer>
  );
}
