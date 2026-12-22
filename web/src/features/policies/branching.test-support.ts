/** 测试复用内置 Skill 的完整契约样例，每次解析避免跨用例修改。 */
import example from "../../../../src/agent_platform/modules/agents/builtin/zen-jdm/examples/branching-policy.json";
import nested from "../../../../src/agent_platform/modules/agents/builtin/zen-jdm/examples/branching-nested-policy.json";
import { bundleSchema } from "../../api/contracts";
export const branchBundle = () => bundleSchema.parse(example);
export const nestedBranchBundle = () => bundleSchema.parse(nested);
