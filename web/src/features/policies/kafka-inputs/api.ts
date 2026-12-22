/** 候选作用域的 Kafka 消息来源与纯预览；全部校验结果以服务端为准。 */
import { api } from "../../../api/client";
import type { JsonObject } from "../../../api/contracts";
import {
  kafkaInputPreviewSchema,
  kafkaInputSourcePageSchema,
  kafkaInputSourceSchema,
  type KafkaInputEntry,
} from "../../../api/kafkaInputContracts";
const base = (changeId: string) => `/changes/${encodeURIComponent(changeId)}`;
interface SourcePageQuery {
  changeId: string;
  limit: number;
  offset: number;
  signal: AbortSignal;
}
interface SourceQuery {
  changeId: string;
  triggerId: string;
  revision: number;
  signal: AbortSignal;
}
interface PreviewCommand {
  changeId: string;
  mapping: KafkaInputEntry;
  sample: JsonObject;
  inputSchema: JsonObject;
  signal: AbortSignal;
}
export const kafkaInputApi = {
  list: ({ changeId, limit, offset, signal }: SourcePageQuery) =>
    api.request(
      `${base(changeId)}/kafka-input-sources?limit=${limit}&offset=${offset}`,
      kafkaInputSourcePageSchema,
      { signal },
    ),
  source: ({ changeId, triggerId, revision, signal }: SourceQuery) =>
    api.request(
      `${base(changeId)}/kafka-input-sources/${encodeURIComponent(triggerId)}?revision=${revision}`,
      kafkaInputSourceSchema,
      { signal },
    ),
  preview: ({
    changeId,
    mapping,
    sample,
    inputSchema,
    signal,
  }: PreviewCommand) =>
    api.request(
      `${base(changeId)}/kafka-input-preview`,
      kafkaInputPreviewSchema,
      {
        method: "POST",
        body: { mapping, sample, input_schema: inputSchema },
        signal,
      },
    ),
};
