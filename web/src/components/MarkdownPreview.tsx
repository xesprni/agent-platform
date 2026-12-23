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

/** 只切独立段落。容器块和缩进代码可能跨空行，引用定义/脚注可能回指前文，保守整篇解析。 */
function streamingBlocks(text: string): string[] {
  if (
    /^(?: {0,3}(?:`{3,}|~{3,}|>|[-+*](?:\s|$)|\d+[.)](?:\s|$)|\[|<)| {4}|\t)/m.test(
      text,
    ) ||
    text.includes("[^")
  )
    return [text];
  return text.split(/\r?\n\r?\n/);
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
