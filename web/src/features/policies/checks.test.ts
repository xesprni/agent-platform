import { expect, it } from "vitest";
import { changeSchema } from "../../api/contracts";
import { emptyBundle } from "./api";
import { checkReportSchema, currentCheckPassed } from "./checks";
const candidate = changeSchema.parse({
  id: "c",
  policy_id: "p",
  revision: 3,
  status: "DRAFT",
  bundle: emptyBundle(),
  base_version: 1,
  content_digest: "hash",
  check_report: {
    revision: 3,
    content_digest: "hash",
    base_version: 1,
    requirements_digest: "req",
    passed: true,
    checks: [
      { name: "compile", required: true, status: "PASSED" },
      { name: "historical_replay", required: false, status: "NOT_APPLICABLE" },
    ],
    evidence: { fixed_sample_runs: {}, replay_run_ids: [] },
  },
});
it("仅接受与当前候选一致且必需项通过的服务端报告", () =>
  expect(currentCheckPassed(candidate)).toBe(true));
it("修订变化或摘要变化立即失效", () => {
  expect(currentCheckPassed({ ...candidate, revision: 4 })).toBe(false);
  expect(currentCheckPassed({ ...candidate, content_digest: "new" })).toBe(
    false,
  );
});
it("服务端报告缺失不得显示为通过", () =>
  expect(currentCheckPassed({ ...candidate, check_report: null })).toBe(false));
it("整体passed不能掩盖必需项未执行", () =>
  expect(
    currentCheckPassed({
      ...candidate,
      check_report: {
        ...checkReportSchema.parse(candidate.check_report),
        checks: [{ name: "fixed_samples", required: true, status: "NOT_RUN" }],
      },
    }),
  ).toBe(false));
it("缺少编译检查的报告不能被认作通过", () =>
  expect(
    currentCheckPassed({
      ...candidate,
      check_report: {
        ...checkReportSchema.parse(candidate.check_report),
        checks: [],
      },
    }),
  ).toBe(false));
