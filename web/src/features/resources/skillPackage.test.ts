/** 文件路径、真实UTF-8预算和包内引用的客户端契约。 */
import { expect, it } from "vitest";
import {
  resolveSkillReference,
  skillPackageProblems,
  skillPathProblem,
  utf8Bytes,
} from "./skillPackage";

it("拒绝路径穿越/编码/重名/文件目录冲突，允许普通中文相对文件", () => {
  for (const path of [
    "../x.py",
    "/x.py",
    "refs//x.md",
    "refs/./x.md",
    "refs\\x.md",
    "refs/%2e/x.md",
    "http:x",
    "refs/SKILL.md",
    "x\u0000.py",
  ])
    expect(skillPathProblem(path)).toBeTruthy();
  expect(skillPathProblem("references/字段.md")).toBeUndefined();
  expect(skillPathProblem("A.py", ["a.py"])).toMatch("同名");
  expect(skillPathProblem("refs", ["refs/a.md"])).toMatch("冲突");
  expect(skillPathProblem("refs/a.md", ["refs"])).toMatch("冲突");
});

it("中文按字节而非字符限制，根入口与附属总量均核验", () => {
  expect(utf8Bytes("中文")).toBe(6);
  expect(skillPackageProblems({ content: "", files: [] })[0].path).toBe(
    "SKILL.md",
  );
  expect(
    skillPackageProblems({
      content: "root",
      files: [{ path: "refs/a.md", content: "中".repeat(86000) }],
    }).some(
      (problem) =>
        problem.path === "refs/a.md" && problem.message.includes("UTF-8"),
    ),
  ).toBe(true);
  expect(
    skillPackageProblems({
      content: "root",
      files: [
        { path: "refs/a", content: "a".repeat(250000) },
        { path: "refs/b", content: "b".repeat(250000) },
        { path: "refs/c", content: "c".repeat(250000) },
      ],
    }).some((problem) => problem.message.includes("512")),
  ).toBe(true);
});

it("相对引用可以回父目录但不能越包根，缺失不会变成网络请求", () => {
  const paths = ["SKILL.md", "refs/a.md", "scripts/main.py"];
  expect(
    resolveSkillReference({
      currentPath: "refs/a.md",
      href: "../scripts/main.py#example",
      paths,
    }),
  ).toBe("scripts/main.py");
  for (const href of [
    "../../secret",
    "/etc/passwd",
    "https://example.com/x",
    "missing.md",
    "%ZZ",
  ])
    expect(
      resolveSkillReference({ currentPath: "SKILL.md", href, paths }),
    ).toBeUndefined();
});

it("入口正文按 Unicode 码点计数，UTF-8 字节预算独立生效", () => {
  const content = "😀".repeat(64000);
  expect(skillPackageProblems({ content, files: [] })).toEqual([]);
  const errors = skillPackageProblems({ content: content + "字", files: [] });
  expect(errors.map((error) => error.message)).toEqual([
    "入口正文最多64000个字符。",
    "单文件最多256000个UTF-8字节。",
  ]);
});
