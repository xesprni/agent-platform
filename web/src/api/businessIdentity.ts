/** 业务编号在请求边界校验；长度由后端 OpenAPI 生成，原值不做裁剪或数值转换。 */
import { z } from "zod";
import { businessIdConstraints } from "./generated/businessIdentity";

export const businessIdSchema = z.string().superRefine((value, context) => {
  const length = Array.from(value).length;
  if (length < businessIdConstraints.minLength)
    context.addIssue({ code: "custom", message: "请填写业务 ID。" });
  else if (length > businessIdConstraints.maxLength)
    context.addIssue({
      code: "custom",
      message: `业务 ID 最多 ${businessIdConstraints.maxLength} 个字符。`,
    });
  else if (value.trim() !== value || !value.trim())
    context.addIssue({ code: "custom", message: "业务 ID 不能包含首尾空白。" });
  else if (/\p{C}/u.test(value))
    context.addIssue({ code: "custom", message: "业务 ID 不能包含控制字符。" });
});

export function businessIdError(value: string): string | undefined {
  const result = businessIdSchema.safeParse(value);
  return result.success ? undefined : result.error.issues[0]?.message;
}
