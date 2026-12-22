/** 验证静态管理台使用固定产品名称。 */
import { describe, expect, it } from "vitest";
import { ProductBrand } from "./branding";

describe("ProductBrand", () => {
  it("uses the fixed display name for every frontend build", () => {
    expect(ProductBrand.NAME).toBe("AGENT-PLATFORM");
  });
});
