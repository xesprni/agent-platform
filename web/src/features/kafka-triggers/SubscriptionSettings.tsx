/** 共享订阅修订仅在全部触发器停用后调整，保留稳定来源与消费位置。 */
import {
  Button,
  Feedback,
  Field,
  Input,
  Loading,
  MetadataList,
} from "../../components/ui";
import {
  TriggerPresentation,
  type KafkaSubscription,
  type KafkaTrigger,
} from "./types";
import { useTriggerSubscription } from "./useTriggerSubscription";
import { UnsavedChangesGuard } from "../../components/overlay/UnsavedChangesGuard";
import { useSubscriptionRevision } from "./useSubscriptionRevision";

export function SubscriptionSettings({
  trigger,
  canEdit,
}: {
  trigger: KafkaTrigger;
  canEdit: boolean;
}) {
  const query = useTriggerSubscription(trigger.connection_id, trigger.topic);
  return (
    <>
      <Loading {...query} retry={query.reload} />
      {query.data && (
        <SubscriptionRevision
          key={`${query.data.id}:${query.data.revision}`}
          subscription={query.data}
          canEdit={canEdit}
          reload={query.reloadAsync}
        />
      )}
    </>
  );
}
function SubscriptionRevision({
  subscription,
  canEdit,
  reload,
}: {
  subscription: KafkaSubscription;
  canEdit: boolean;
  reload: () => Promise<void>;
}) {
  const {
    revision,
    setRevision,
    pending,
    error,
    revisionError,
    phase,
    submit,
    dirty,
  } = useSubscriptionRevision({ subscription, reload });
  return (
    <>
      <UnsavedChangesGuard
        dirty={dirty}
        resourceKey={`kafka-subscription:${subscription.id}:${subscription.revision}`}
        resourceName="共享订阅修订"
      />
      <MetadataList
        items={[
          { label: "数据源", value: subscription.connection_name },
          { label: "Topic", value: subscription.topic },
          { label: "来源编号", value: subscription.source_id },
          { label: "消费组", value: subscription.consumer_group },
          {
            label: "首次起点",
            value:
              TriggerPresentation.initialPositions[
                subscription.initial_position
              ],
          },
          { label: "已初始化分区", value: subscription.initialized_partitions },
          { label: "启用触发器", value: subscription.enabled_triggers },
        ]}
      />
      {canEdit && (
        <form
          className="kafka-subscription-revision"
          noValidate
          onSubmit={(event) => {
            event.preventDefault();
            void submit();
          }}
        >
          <Field
            label="新的固定连接修订"
            error={revisionError}
            hint={
              subscription.enabled_triggers
                ? "请先停用该 Topic 的全部触发器，再调整共享修订。"
                : "只更换公开连接修订，来源编号、消费组及位置保持不变。"
            }
          >
            <Input
              type="number"
              min={1}
              step={1}
              value={revision}
              disabled={
                pending ||
                phase !== "ready" ||
                subscription.enabled_triggers > 0
              }
              onChange={(event) => setRevision(event.target.value)}
            />
          </Field>
          <Button
            type="submit"
            disabled={pending || subscription.enabled_triggers > 0}
          >
            {phase === "unknown"
              ? "核验订阅状态"
              : phase === "submitted"
                ? "重新读取状态"
                : "保存共享修订"}
          </Button>
          <Feedback error={error} />
          {phase === "unknown" && (
            <small>共享修订的保存结果尚未确认，本次只读取订阅状态。</small>
          )}
        </form>
      )}
    </>
  );
}
