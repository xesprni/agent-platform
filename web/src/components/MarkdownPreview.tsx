/** Markdown 阅读使用成熟解析器，禁用原始 HTML 和自动远程资源请求。 */
import { memo } from "react";
import ReactMarkdown, {
  type Components,
  defaultUrlTransform,
} from "react-markdown";
import remarkGfm from "remark-gfm";
import { Square, SquareCheck } from "lucide-react";
import { CodeBlock } from "./json";

export interface MarkdownPreviewProps {
  text: string;
  className?: string;
  streaming?: boolean;
}
const plugins = [remarkGfm];
const components: Components = {
  a: ({ href, children }) =>
    href ? (
      <a href={href} target="_blank" rel="noopener noreferrer">
        {children}
      </a>
    ) : (
      <span>{children}</span>
    ),
  img: ({ alt }) => (
    <span className="markdown-preview__image">
      [图片：{alt || "未提供说明"}]
    </span>
  ),
  pre: ({ children }) => (
    <div className="markdown-preview__code">{children}</div>
  ),
  code: ({ children, className: codeClass }) =>
    codeClass || String(children).endsWith("\n") ? (
      <CodeBlock
        text={String(children).replace(/\n$/, "")}
        language={codeClass?.replace("language-", "")}
      />
    ) : (
      <code>{children}</code>
    ),
  table: ({ children }) => (
    <div className="table-scroll">
      <table>{children}</table>
    </div>
  ),
  input: ({ checked }) => (
    <span role="img" aria-label={checked ? "已完成" : "未完成"}>
      {checked ? (
        <SquareCheck size={14} aria-hidden="true" />
      ) : (
        <Square size={14} aria-hidden="true" />
      )}
    </span>
  ),
};

const MarkdownBlock = memo(function MarkdownBlock({ text }: { text: string }) {
  return (
    <ReactMarkdown
      remarkPlugins={plugins}
      skipHtml
      urlTransform={defaultUrlTransform}
      components={components}
    >
      {text}
    </ReactMarkdown>
  );
});

/** 引用定义和脚注可能回指前文，整篇解析。围栏内部保留原换行，列表等容器保留连续后文。 */
function streamingBlocks(text: string): string[] {
  if (/^ {0,3}\[/m.test(text) || text.includes("[^")) return [text];
  const blocks: string[] = [];
  let start = 0;
  let fence = "";
  // 只扫描可能影响段落边界的行。遇到不确定的嵌套结构，已闭合的前文仍可复用。
  const boundaries =
    /^ {0,3}(?:\x60{3,}|~{3,})[^\r\n]*|^(?: {0,3}(?:>|[-+*](?:\s|$)|\d+[.)](?:\s|$)|<)| {4}|\t)|\r?\n(?:\r?\n)+/gm;
  for (const match of text.matchAll(boundaries)) {
    const token = match[0];
    const line = token.trimStart();
    if (fence) {
      if (
        line.startsWith(fence) &&
        !line.slice(fence.length).replaceAll(fence[0], "").trim()
      )
        fence = "";
      continue;
    }
    if (token.startsWith("\n") || token.startsWith("\r")) {
      if (match.index > start) blocks.push(text.slice(start, match.index));
      start = match.index + token.length;
      continue;
    }
    const marker = /^(?:\x60{3,}|~{3,})/.exec(line);
    if (!marker) break;
    fence = marker[0];
  }
  blocks.push(text.slice(start));
  return blocks;
}

/** 流式闭合段落复用同一 Markdown 树，完成时恢复完整文档解析和复制语义。 */
export const MarkdownPreview = memo(function MarkdownPreview({
  text,
  className = "",
  streaming = false,
}: MarkdownPreviewProps) {
  const blocks = streaming ? streamingBlocks(text) : [text];
  return (
    <div className={["markdown-preview", className].join(" ")}>
      {blocks.map((block, index) => (
        <MarkdownBlock key={index} text={block} />
      ))}
    </div>
  );
});
