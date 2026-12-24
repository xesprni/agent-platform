/** 本地文件边界与后端 Document 逐项一致，服务端仍独立复验。 */
import { SpaceLimits } from "./spaceApi";

const reserved = new Set(["user", "agent", "session", "resources", "temp"]);
const encoder = new TextEncoder();

function validSegment(value: string) {
  return (
    value.length > 0 &&
    value.trim() === value &&
    !value.startsWith(".") &&
    !value.endsWith(".") &&
    !value.includes("..") &&
    !reserved.has(value.toLowerCase()) &&
    encoder.encode(value).byteLength <= SpaceLimits.segmentBytes &&
    /^[\p{L}\p{N}_ .()（）-]+$/u.test(value)
  );
}

/** 拒绝本地路径、嵌入资源及非文本字节，错误直接留在表单。 */
export function validateDocument(filename: string, content: string): void {
  if (
    !validSegment(filename) ||
    !validSegment(filename.normalize("NFKC")) ||
    !/\.(md|txt|markdown)$/i.test(filename)
  )
    throw new Error("请提供安全文件名，扩展名须为 .md、.markdown 或 .txt。");
  if (!content.trim() || encoder.encode(content).byteLength > SpaceLimits.bytes)
    throw new Error("请提供非空的 256 KiB 以内文本。");
  const invalid = Array.from(content).some((character) => {
    const code = character.charCodeAt(0);
    return (
      (code < 32 && !["\n", "\r", "\t"].includes(character)) || code === 127
    );
  });
  if (
    invalid ||
    /!\[|<\s*(?:img|svg|iframe|picture|object|embed)\b|\bdata\s*:/i.test(
      content,
    )
  )
    throw new Error("纯文本不支持控制符、内嵌资源或 data URI。");
}
