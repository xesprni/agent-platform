/** 仅组织画布草稿和输入类型声明；消息校验、路径求值均由后端执行。 */
import {
  jsonObject,
  type JsonObject,
  type PolicyBundle,
} from "../../../api/contracts";
import type {
  KafkaInputEntry,
  KafkaInputSource,
} from "../../../api/kafkaInputContracts";

export function createMapping(source: KafkaInputSource): KafkaInputEntry {
  if (!source.message_schema || !source.schema_digest)
    throw new Error("此触发器尚未声明消息 Schema，请先编辑触发器。");
  return {
    trigger_id: source.trigger_id,
    source_revision: source.source_revision,
    source_schema: source.message_schema,
    source_schema_digest: source.schema_digest,
    request: {
      request_id: "",
      business_id: "",
      subject_id: "",
      event_time: "",
    },
    data: {},
  };
}
export function updateMapping(
  bundle: PolicyBundle,
  mapping: KafkaInputEntry,
): PolicyBundle {
  const entries = bundle.kafka_inputs?.entries ?? [];
  return {
    ...bundle,
    kafka_inputs: {
      schema_version: 1,
      entries: entries.some((item) => item.trigger_id === mapping.trigger_id)
        ? entries.map((item) =>
            item.trigger_id === mapping.trigger_id ? mapping : item,
          )
        : [...entries, mapping],
    },
  };
}
export function removeMapping(
  bundle: PolicyBundle,
  triggerId: string,
): PolicyBundle {
  const entries =
    bundle.kafka_inputs?.entries.filter(
      (item) => item.trigger_id !== triggerId,
    ) ?? [];
  if (entries.length)
    return { ...bundle, kafka_inputs: { schema_version: 1, entries } };
  const next = { ...bundle };
  delete next.kafka_inputs;
  return next;
}
function fieldSchema(schema: JsonObject, pointer: string): JsonObject {
  let current = schema;
  if (!pointer) return current;
  for (const encoded of pointer.slice(1).split("/")) {
    const key = encoded.replace(/~1/g, "/").replace(/~0/g, "~");
    const isArray =
      current.type === "array" ||
      (Array.isArray(current.type) && current.type.includes("array"));
    const properties = jsonObject.safeParse(current.properties);
    const next = jsonObject.safeParse(
      isArray
        ? current.items
        : properties.success
          ? properties.data[key]
          : undefined,
    );
    if (!next.success)
      throw new Error(`无法根据来源 Schema 确定字段 ${pointer} 的类型。`);
    current = next.data;
  }
  return current;
}
function mergeProperties(
  previous: JsonObject,
  properties: Record<string, JsonObject>,
  required: string[],
): JsonObject {
  if (previous.type !== undefined && previous.type !== "object")
    throw new Error("当前输入类型不是对象，请先修正输入 Schema。");
  const old = jsonObject.parse(previous.properties ?? {});
  const merged = { ...old };
  for (const [key, next] of Object.entries(properties)) {
    if (Object.hasOwn(old, key)) {
      const original = jsonObject.parse(old[key]);
      if (
        original.type !== undefined &&
        JSON.stringify(original.type) !== JSON.stringify(next.type)
      )
        throw new Error(
          `输入字段 ${key} 已有不同类型；请显式处理冲突，现有声明未覆盖。`,
        );
      merged[key] = { ...next, ...original };
    } else merged[key] = next;
  }
  const existingRequired = Array.isArray(previous.required)
    ? previous.required.filter(
        (name): name is string => typeof name === "string",
      )
    : [];
  return {
    ...previous,
    type: "object",
    properties: merged,
    required: [...new Set([...existingRequired, ...required])],
  };
}
export function mergeMappingInputSchema(
  bundle: PolicyBundle,
  mapping: KafkaInputEntry,
): JsonObject {
  const data = Object.fromEntries(
    Object.entries(mapping.data).map(([name, pointer]) => [
      name,
      fieldSchema(mapping.source_schema, pointer),
    ]),
  );
  const properties = jsonObject.parse(bundle.input_schema.properties ?? {});
  const dataSchema = mergeProperties(
    jsonObject.parse(properties.data ?? {}),
    data,
    Object.keys(data),
  );
  const scalar: Record<string, JsonObject> = Object.fromEntries(
    ["request_id", "business_id", "subject_id", "event_time", "scenario"].map(
      (name) => [name, { type: "string" }],
    ),
  );
  const result = mergeProperties(
    bundle.input_schema,
    { ...data, ...scalar, data: dataSchema },
    [...Object.keys(data), ...Object.keys(scalar), "data"],
  );
  const resultProperties = jsonObject.parse(result.properties);
  resultProperties.data = dataSchema;
  return { ...result, properties: resultProperties };
}
