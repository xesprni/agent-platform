/** 有界纯预览自动防抖；取消和序号保护确保旧请求不能覆盖当前映射。 */
import { useEffect, useRef, useState } from "react";
import { kafkaInputConstraints } from "../../../api/generated/kafkaInputConstraints";
import { errorMessage } from "../../../api/client";
import type { JsonObject } from "../../../api/contracts";
import type {
  KafkaInputEntry,
  KafkaInputPreview as Preview,
} from "../../../api/kafkaInputContracts";
import {
  Button,
  Disclosure,
  Feedback,
  JsonDetails,
  JsonEditor,
  JsonView,
  Loading,
} from "../../../components/ui";
import { usePolicyInput } from "../PolicyDraftInputs";
import { kafkaInputApi } from "./api";
import { KafkaInputEditorDefaults } from "./constants";

export function KafkaInputPreview({
  changeId,
  mapping,
  inputSchema,
  active,
}: {
  changeId: string;
  mapping: KafkaInputEntry;
  inputSchema: JsonObject;
  active: boolean;
}) {
  const [sample, setSample] = useState<JsonObject | null>(null);
  const [rawDirty, setRawDirty] = useState(false);
  const [preview, setPreview] = useState<Preview>();
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const [retry, setRetry] = useState(0);
  const sequence = useRef(0);
  usePolicyInput(rawDirty);
  usePolicyInput(sample !== null, false);
  const signature = JSON.stringify({ mapping, sample, inputSchema });
  const argumentsRef = useRef({ mapping, sample, inputSchema });
  argumentsRef.current = { mapping, sample, inputSchema };
  useEffect(() => {
    const { mapping, sample, inputSchema } = argumentsRef.current;
    const current = ++sequence.current;
    const controller = new AbortController();
    setPreview(undefined);
    setError("");
    setPending(false);
    if (
      !active ||
      sample === null ||
      rawDirty ||
      Object.values(mapping.request).some((path) => !path)
    )
      return () => controller.abort();
    setPending(true);
    const timer = window.setTimeout(() => {
      void kafkaInputApi
        .preview({
          changeId,
          mapping,
          sample,
          inputSchema,
          signal: controller.signal,
        })
        .then((result) => {
          if (!controller.signal.aborted && sequence.current === current)
            setPreview(result);
        })
        .catch((cause: unknown) => {
          if (!controller.signal.aborted && sequence.current === current)
            setError(errorMessage(cause));
        })
        .finally(() => {
          if (!controller.signal.aborted && sequence.current === current)
            setPending(false);
        });
    }, KafkaInputEditorDefaults.previewDebounceMs);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [changeId, signature, active, rawDirty, retry]);
  return (
    <section className="kafka-input-preview" aria-label="消息映射预览">
      <h3>示例预览</h3>
      <p className="muted">
        应用示例后自动校验。仅转换输入，不创建运行，也不连接
        Kafka。示例不会写入策略版本。
      </p>
      <JsonEditor
        label="Kafka 消息示例"
        value={sample ?? {}}
        onApply={(value) => {
          if (
            mapping.cashier_withdraw_v1_site &&
            ["userId", "amount", "usdtRate", "createTime"].some(
              (field) =>
                typeof value[field] === "number" &&
                !Number.isSafeInteger(value[field]),
            )
          )
            throw new Error(
              "钱包示例中的大整数或小数请加双引号，保留原始精度。Kafka 实际消息支持直接发送 Java 数值。",
            );
          if (
            new TextEncoder().encode(JSON.stringify(value)).byteLength >
            kafkaInputConstraints.maxPreviewBytes
          )
            throw new Error(
              `示例大小不能超过 ${kafkaInputConstraints.maxPreviewBytes} 字节。`,
            );
          setSample(value);
        }}
        onDirtyChange={setRawDirty}
      />
      {rawDirty && <p role="status">示例尚未应用，暂不预览。</p>}
      <Loading
        loading={pending}
        error={error}
        retry={() => setRetry((value) => value + 1)}
      />
      {preview && (
        <>
          <p role="status">
            {preview.valid
              ? "输入校验通过 · 尚未执行策略"
              : "输入校验未通过 · 尚未执行策略"}
          </p>
          {preview.diagnostics.map((item, index) => (
            <Feedback
              key={index}
              placement="inline"
              error={`${item.code}${item.target_field ? ` · 目标 ${item.target_field}` : ""}${item.source_pointer !== null ? ` · 来源 ${item.source_pointer || "消息根对象"}` : ""}${item.schema_path ? ` · Schema ${item.schema_path}` : ""}`}
            />
          ))}
          {preview.request && (
            <Disclosure title="规范化执行请求" defaultOpen>
              <JsonView value={preview.request} />
            </Disclosure>
          )}
          {preview.inputs && (
            <JsonDetails title="策略 request 实际输入" value={preview.inputs} />
          )}
        </>
      )}
      {sample !== null && (
        <Button
          variant="quiet"
          onClick={() => setSample(null)}
          disabled={rawDirty}
        >
          清除已应用示例
        </Button>
      )}
    </section>
  );
}
