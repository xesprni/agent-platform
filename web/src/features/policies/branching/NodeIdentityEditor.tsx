/** 节点重命名同时更新引用；更换组件身份之前保护其他尚未应用的输入。 */
import { useState } from "react";
import type { PolicyBundle, PolicyNode } from "../../../api/contracts";
import { Button, Field, Input, Feedback } from "../../../components/ui";
import { usePolicyDraftInputs, usePolicyInput } from "../PolicyDraftInputs";
import { renamePolicyNode } from "./draft";

export function NodeIdentityEditor({
  node,
  bundle,
  disabled,
  onChange,
  onRenamed,
}: {
  node: PolicyNode;
  bundle: PolicyBundle;
  disabled: boolean;
  onChange: (bundle: PolicyBundle) => void;
  onRenamed?: (id: string) => void;
}) {
  const [name, setName] = useState(node.id);
  const [error, setError] = useState("");
  const report = usePolicyInput(name !== node.id);
  const { protect } = usePolicyDraftInputs();
  return (
    <section aria-label="修改节点标识">
      <Field label="新节点 ID">
        <Input
          disabled={disabled}
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
      </Field>
      <Button
        disabled={disabled || name === node.id}
        onClick={() => {
          try {
            const id = name.trim();
            const graph = renamePolicyNode(bundle.graph, node.id, id);
            report(false);
            protect(() => {
              onChange({ ...bundle, graph });
              onRenamed?.(id);
            });
            report(true);
            setError("");
          } catch (cause) {
            setError(cause instanceof Error ? cause.message : "节点标识无效");
          }
        }}
      >
        应用节点 ID
      </Button>
      <Feedback placement="inline" error={error} />
    </section>
  );
}
