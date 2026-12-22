/** 编译期断言确保请求字段、CAS 和动作关联不再退化成手写 unknown。 */
import { expectTypeOf, it } from "vitest";
import type {
  ChangeActionArguments,
  CreateConnectionRequest,
  ResumeAgentRequest,
  RollbackPolicyRequest,
  SendAgentMessageRequest,
} from "./requests";
type Assignable<Actual, Expected> = Actual extends Expected ? true : false;
type InvalidConnection = {
  name: string;
  kind: "doris";
  config: { port: string };
};
type InvalidRollback = {
  target_version: number;
  expected_version: null;
  reason: string;
  idempotency_key: string;
};

it("Agent 发送要求幂等键，恢复决策仅允许服务端枚举", () => {
  expectTypeOf<{
    content: string;
    idempotency_key: string;
  }>().toMatchTypeOf<SendAgentMessageRequest>();
  expectTypeOf<
    Assignable<{ content: string }, SendAgentMessageRequest>
  >().toEqualTypeOf<false>();
  expectTypeOf<{ decision: "approve" }>().toMatchTypeOf<ResumeAgentRequest>();
  expectTypeOf<
    Assignable<{ decision: "publish" }, ResumeAgentRequest>
  >().toEqualTypeOf<false>();
});
it("连接字段类型与策略回滚版本取自 OpenAPI", () => {
  expectTypeOf<{
    name: string;
    kind: "doris";
    config: { port: number };
  }>().toMatchTypeOf<CreateConnectionRequest>();
  expectTypeOf<
    Assignable<InvalidConnection, CreateConnectionRequest>
  >().toEqualTypeOf<false>();
  expectTypeOf<
    Assignable<InvalidRollback, RollbackPolicyRequest>
  >().toEqualTypeOf<false>();
});
it("检查与发布不能互换请求体，拒绝必须包含原因", () => {
  expectTypeOf<
    ["check", { expected_revision: number }]
  >().toMatchTypeOf<ChangeActionArguments>();
  expectTypeOf<
    Assignable<["check", { idempotency_key: string }], ChangeActionArguments>
  >().toEqualTypeOf<false>();
  expectTypeOf<
    Assignable<["reject", { expected_revision: number }], ChangeActionArguments>
  >().toEqualTypeOf<false>();
});
