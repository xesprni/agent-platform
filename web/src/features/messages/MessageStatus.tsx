/** 消息领域决定状态语义，共享Status负责一致外观和技术原值提示。 */
import { Status, type StatusTone } from "../../components/ui";
import { MessagePresentation } from "./contracts";

const tones: Readonly<Record<string, StatusTone>> = {
  RECEIVED: "neutral",
  SUBMIT_RETRY_WAIT: "warning",
  ACCEPTED: "success",
  REJECTED: "danger",
  FAILED: "danger",
  PARTIAL: "warning",
};
export function MessageStatus({
  value,
  operation = false,
}: {
  value: string;
  operation?: boolean;
}) {
  const labels = operation
    ? MessagePresentation.operationStatuses
    : MessagePresentation.statuses;
  return (
    <Status
      value={value}
      label={labels[value] ?? value}
      tone={tones[value] ?? "neutral"}
    />
  );
}
