/** 同一服务端渲染器自动计算草稿预览；关闭只取消读取，不改变配置。 */
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../../api/client";
import type { components } from "../../api/generated/openapi";
import { jsonObject } from "../../api/contracts";
import { Field, Textarea, Loading } from "../../components/ui";
import {
  PromptPreviewResult,
  promptPreviewSchema,
} from "./PromptPreviewResult";
import { useConfigPreview } from "./useConfigPreview";
import "./prompt-preview.css";
import type { AgentConfig } from "./types";

export function PromptPreview({
  profileId,
  revision,
  config,
  onDirtyChange,
}: {
  profileId: string;
  revision: number;
  config: AgentConfig;
  onDirtyChange?: (dirty: boolean) => void;
}) {
  const [content, setContent] = useState("");
  const [json, setJson] = useState("{}");
  const callback = useRef(onDirtyChange);
  callback.current = onDirtyChange;
  const dirty = content !== "" || json !== "{}";
  useEffect(() => {
    callback.current?.(dirty);
  }, [dirty]);
  useEffect(
    () => () => {
      callback.current?.(false);
    },
    [],
  );
  const structured = config.prompt.input_mode === "json";
  const input = useMemo(() => {
    try {
      return {
        value: structured ? jsonObject.parse(JSON.parse(json)) : null,
        error: "",
      };
    } catch {
      return { value: null, error: "请输入有效的JSON对象，原输入已保留。" };
    }
  }, [structured, json]);
  const fingerprint = JSON.stringify({
    profileId,
    revision,
    config,
    content,
    json,
  });
  const preview = useConfigPreview({
    fingerprint,
    enabled: !input.error,
    load: async (signal) => {
      return api.request(
        `/agents/${encodeURIComponent(profileId)}/prompt-preview`,
        promptPreviewSchema,
        {
          method: "POST",
          signal,
          body: {
            expected_revision: revision,
            config,
            sample: { content, structured_input: input.value },
          } satisfies components["schemas"]["PromptPreviewCommand"],
        },
      );
    },
  });
  return (
    <section className="form-stack" aria-label="提示词预览内容">
      <div className="form-grid">
        <Field
          label={structured ? "预览附加说明" : "预览输入"}
          hint="修改后自动更新；此预览不会调用模型。"
        >
          <Textarea
            rows={2}
            value={content}
            onChange={(event) => setContent(event.target.value)}
          />
        </Field>
        {structured && (
          <Field label="预览 JSON 输入" error={input.error}>
            <Textarea
              rows={3}
              value={json}
              onChange={(event) => setJson(event.target.value)}
            />
          </Field>
        )}
      </div>
      <Loading
        loading={preview.pending}
        error={preview.error}
        retry={preview.retry}
      />
      {preview.value && <PromptPreviewResult value={preview.value} />}
    </section>
  );
}
