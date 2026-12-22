/** 预览按真实换行呈现任务与示例；协议原文保留为次级查看入口。 */
import { z } from "zod";
import { Disclosure, JsonView, CodeBlock } from "../../components/ui";
export const promptPreviewSchema = z
  .object({
    rendered_task: z.string(),
    example_messages: z
      .array(
        z.object({ role: z.enum(["user", "assistant"]), content: z.string() }),
      )
      .default([]),
    protocol_version: z.number().optional(),
    input_mode: z.string().optional(),
    context_is_preview: z.boolean().optional(),
  })
  .passthrough();
export type PromptPreviewValue = z.infer<typeof promptPreviewSchema>;
export function PromptPreviewResult({ value }: { value: PromptPreviewValue }) {
  return (
    <section aria-label="本次提示词预览" className="form-stack">
      <h3>渲染后的任务</h3>
      {value.context_is_preview && (
        <p className="muted">这是示例预览；实际运行采用已验证的会话上下文。</p>
      )}
      <CodeBlock text={value.rendered_task} />
      {value.example_messages.length > 0 && (
        <>
          <h3>配置示例（仅请求前缀）</h3>
          {value.example_messages.map((item, index) => (
            <article key={index}>
              <strong>{item.role === "user" ? "示例输入" : "示例输出"}</strong>
              <CodeBlock text={item.content} />
            </article>
          ))}
        </>
      )}
      <Disclosure title="完整预览数据">
        <JsonView value={value} />
      </Disclosure>
    </section>
  );
}
