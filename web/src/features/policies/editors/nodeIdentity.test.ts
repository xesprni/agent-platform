import { expect, it } from "vitest";
import { nextNodeId } from "./nodeIdentity";
it("类型序号避开当前包内所有同名节点，不修改已有标识", () => {
  const nodes = [
    { id: "ruleset_1" },
    { id: "ruleset_2" },
    { id: "node-existing-uuid" },
  ];
  expect(nextNodeId("ruleset", nodes)).toBe("ruleset_3");
  expect(nextNodeId("data", nodes)).toBe("data_1");
  expect(nodes[2].id).toBe("node-existing-uuid");
});
