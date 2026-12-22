/** 自动生成自后端模型能力的新输入与历史读取默认工厂；运行pnpm api:generate，禁止手改。 */
import type { components } from "./openapi";
type ModelCapabilityDefaults = Required<
  Omit<components["schemas"]["ModelCapabilityDeclaration"], "context_window">
> &
  Pick<components["schemas"]["ModelCapabilityDeclaration"], "context_window">;
export const modelContextWindowLimits = { minimum: 1000 };
export const modelCapabilityDefaults: ModelCapabilityDefaults = {
  streaming: false,
  structured_output: false,
  temperature: false,
  top_p: false,
};
/** 只补历史读取缺项，不能用于新登记能力声明。 */
export const historicalModelCapabilityDefaults: ModelCapabilityDefaults = {
  streaming: true,
  structured_output: false,
  temperature: true,
  top_p: true,
};
