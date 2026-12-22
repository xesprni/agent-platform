/** 投递状态的中文标签与语义由领域提供，UNKNOWN始终保持未确认。 */
import { Status, type StatusTone } from "../../components/ui";
import { DeliveryPresentation } from "./contracts";
const tones: Readonly<Record<string, StatusTone>> = {
  PENDING: "neutral",
  SENDING: "info",
  RETRY_WAIT: "warning",
  SENT: "success",
  FAILED: "danger",
  UNKNOWN: "warning",
  EXPIRED: "neutral",
};
export function DeliveryStatus({ value }: { value: string }) {
  return (
    <Status
      value={value}
      label={DeliveryPresentation.statuses[value] ?? value}
      tone={tones[value] ?? "neutral"}
    />
  );
}
