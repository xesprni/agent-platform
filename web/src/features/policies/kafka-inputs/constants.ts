/** Kafka 编辑器显示参数与后端同源的协议额度。 */
import { kafkaInputConstraints } from "../../../api/generated/kafkaInputConstraints";
import type { KafkaInputEntry } from "../../../api/kafkaInputContracts";
export class KafkaInputEditorDefaults {
  static readonly previewDebounceMs = 300;
  static readonly maxDataFields = kafkaInputConstraints.maxDataFields;
  static readonly maxMappings = kafkaInputConstraints.maxEntries;
  static readonly requestFields: ReadonlyArray<{
    name: keyof KafkaInputEntry["request"];
    label: string;
  }> = [
    { name: "request_id", label: "请求 ID" },
    { name: "business_id", label: "业务 ID" },
    { name: "subject_id", label: "主体 ID" },
    { name: "event_time", label: "事件时间" },
  ];
  static readonly reservedNames: ReadonlySet<string> = new Set(
    kafkaInputConstraints.reservedFields,
  );
  static readonly rootOption = "__whole_message__";
}
