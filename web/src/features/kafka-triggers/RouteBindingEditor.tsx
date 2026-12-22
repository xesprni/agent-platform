/** 每条路由独立配置名称、目标 Workflow 和条件，主规则与新增规则共用同一编辑器。 */
import { Button, Field, Input } from "../../components/ui";
import { kafkaTriggerConstraints } from "../../api/generated/kafkaTriggerConstraints";
import { TriggerResourcePicker } from "./TriggerResourcePicker";
import { RoutingRuleEditor } from "./RoutingRuleEditor";
import type { RouteDraft } from "./routingContracts";

export function RouteBindingEditor({
  route,
  index,
  disabled,
  requirePublished,
  attempted,
  onChange,
  onDirtyChange,
  onRemove,
}: {
  route: RouteDraft;
  index: number;
  disabled: boolean;
  requirePublished: boolean;
  attempted: boolean;
  onChange: (patch: Partial<Omit<RouteDraft, "key">>) => void;
  onDirtyChange: (dirty: boolean) => void;
  onRemove?: () => void;
}) {
  return (
    <section className="kafka-route-card" aria-label={`路由规则 ${index + 1}`}>
      <div className="toolbar">
        <h3>路由规则 {index + 1}</h3>
        {onRemove && (
          <Button disabled={disabled} onClick={onRemove}>
            移除路由 {index + 1}
          </Button>
        )}
      </div>
      <Field
        label={index === 0 ? "路由名称" : `路由名称 ${index + 1}`}
        error={attempted && !route.name.trim() ? "请填写路由名称。" : undefined}
      >
        <Input
          disabled={disabled}
          value={route.name}
          maxLength={kafkaTriggerConstraints.nameMaxLength}
          onChange={(event) => onChange({ name: event.target.value })}
        />
      </Field>
      <TriggerResourcePicker
        resource="policies"
        requirePublished={requirePublished}
        value={route.policyId}
        selectedName={route.policyName}
        error={attempted && !route.policyId ? "请选择 Workflow。" : undefined}
        onChange={(item) =>
          onChange({ policyId: item.id, policyName: item.name })
        }
      />
      <RoutingRuleEditor
        value={route.routingRule}
        disabled={disabled}
        onChange={(routingRule) => onChange({ routingRule })}
        onDirtyChange={onDirtyChange}
      />
    </section>
  );
}
