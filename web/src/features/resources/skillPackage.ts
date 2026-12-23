/** Skill文本包的客户端草稿与提前校验；服务端仍是路径、预算和权限权威。 */
import { z } from "zod";

export class SkillPackageLimits {
  static readonly ROOT = "SKILL.md";
  static readonly MAX_FILES = 64;
  static readonly MAX_ROOT_CHARACTERS = 64000;
  static readonly MAX_FILE_BYTES = 256000;
  static readonly MAX_PACKAGE_BYTES = 512 * 1024;
  static readonly MAX_PATH_CHARACTERS = 240;
  static readonly MAX_SEGMENT_CHARACTERS = 64;
  static readonly MAX_DEPTH = 8;
}
export const skillTextFileSchema = z.object({
  path: z.string(),
  content: z.string(),
});
export const skillPackageSchema = z.object({
  content: z.string(),
  files: z.array(skillTextFileSchema).default([]),
});
export type SkillTextFile = z.infer<typeof skillTextFileSchema>;
export type SkillPackageDraft = z.infer<typeof skillPackageSchema>;
export interface SkillPackageProblem {
  path: string;
  message: string;
}

export function skillPackageFiles(value: SkillPackageDraft): SkillTextFile[] {
  return [
    { path: SkillPackageLimits.ROOT, content: value.content },
    ...value.files,
  ];
}
const encoder = new TextEncoder();
export function utf8Bytes(value: string): number {
  return encoder.encode(value).byteLength;
}

function containsControl(value: string): boolean {
  return Array.from(value).some(
    (character) =>
      character.charCodeAt(0) < 32 || character.charCodeAt(0) === 127,
  );
}
export function skillPackageBytes(value: SkillPackageDraft): number {
  return utf8Bytes(
    JSON.stringify({
      content: value.content,
      files: [...value.files]
        .sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0))
        .map(({ path, content }) => ({ content, path })),
    }),
  );
}

/** 只允许未编码POSIX相对路径，拒绝可产生歧义的大小写、点段和目录前缀冲突。 */
export function skillPathProblem(
  path: string,
  otherPaths: readonly string[] = [],
): string | undefined {
  if (!path || path.trim() !== path || path !== path.normalize("NFC"))
    return "路径不能为空、含首尾空格或使用未规范化字符。";
  if (path.startsWith("/") || /[\\:%]/u.test(path) || containsControl(path))
    return "请使用未编码的相对路径，例如 references/说明.md。";
  const parts = path.split("/");
  if (
    path.length > SkillPackageLimits.MAX_PATH_CHARACTERS ||
    parts.length > SkillPackageLimits.MAX_DEPTH
  )
    return "路径最多240个字符、8层目录。";
  if (
    parts.some(
      (part) =>
        !part ||
        part === "." ||
        part === ".." ||
        part.length > SkillPackageLimits.MAX_SEGMENT_CHARACTERS,
    )
  )
    return "路径不能包含空目录、点段，单段最多64个字符。";
  if (
    parts.some(
      (part) => part.toLowerCase() === SkillPackageLimits.ROOT.toLowerCase(),
    )
  )
    return "SKILL.md是固定入口，不能另建同名文件。";
  const normalized = path.toLowerCase();
  for (const other of otherPaths) {
    const previous = other.normalize("NFC").toLowerCase();
    if (previous === normalized) return "已存在同名文件，路径不区分大小写。";
    if (
      previous.startsWith(normalized + "/") ||
      normalized.startsWith(previous + "/")
    )
      return "文件名与已有目录路径冲突。";
  }
  return undefined;
}

export function skillPackageProblems(
  value: SkillPackageDraft,
  allowEmptyRoot = false,
  packageBytes = skillPackageBytes(value),
): SkillPackageProblem[] {
  const problems: SkillPackageProblem[] = [];
  if (!allowEmptyRoot && !value.content)
    problems.push({
      path: SkillPackageLimits.ROOT,
      message: "请填写技能入口正文。",
    });
  if (
    value.content.length > SkillPackageLimits.MAX_ROOT_CHARACTERS &&
    [...value.content].length > SkillPackageLimits.MAX_ROOT_CHARACTERS
  )
    problems.push({
      path: SkillPackageLimits.ROOT,
      message: "入口正文最多64000个字符。",
    });
  if (value.files.length + 1 > SkillPackageLimits.MAX_FILES)
    problems.push({
      path: "",
      message: "每个技能最多64个文件（含SKILL.md）。",
    });
  const paths = [SkillPackageLimits.ROOT];
  for (const file of value.files) {
    const message = skillPathProblem(file.path, paths);
    if (message) problems.push({ path: file.path, message });
    paths.push(file.path);
  }
  for (const file of skillPackageFiles(value))
    if (utf8Bytes(file.content) > SkillPackageLimits.MAX_FILE_BYTES)
      problems.push({
        path: file.path,
        message: "单文件最多256000个UTF-8字节。",
      });
  if (packageBytes > SkillPackageLimits.MAX_PACKAGE_BYTES)
    problems.push({
      path: "",
      message: "技能包总量不能超过512KiB；绑定后仍受运行总预算限制。",
    });
  return problems;
}

/** Markdown引用仅查本包已有文本；相对点段可解析，但不能越过包根或访问宿主路径。 */
export function resolveSkillReference(options: {
  currentPath: string;
  href: string;
  paths: readonly string[];
}): string | undefined {
  const source = options.href.split(/[?#]/u)[0];
  let decoded: string;
  try {
    decoded = decodeURIComponent(source);
  } catch {
    return undefined;
  }
  if (
    !decoded ||
    decoded.startsWith("/") ||
    /[\\:]/u.test(decoded) ||
    containsControl(decoded)
  )
    return undefined;
  const parts = options.currentPath.split("/").slice(0, -1);
  for (const part of decoded.split("/")) {
    if (part === ".") continue;
    if (part === "..") {
      if (!parts.length) return undefined;
      parts.pop();
    } else if (part) parts.push(part);
  }
  const path = parts.join("/").normalize("NFC");
  return options.paths.includes(path) ? path : undefined;
}
