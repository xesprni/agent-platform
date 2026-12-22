/** Markdown 阅读使用成熟解析器，禁用原始 HTML 和自动远程资源请求。 */
import ReactMarkdown, { defaultUrlTransform } from "react-markdown";
import remarkGfm from "remark-gfm";
import { Square, SquareCheck } from "lucide-react";
import { CodeBlock } from "./json";

export interface MarkdownPreviewProps {
  text: string;
  className?: string;
}

/** 仅渲染固定文本，不执行 HTML、脚本或图片请求；链接须由用户显式打开。 */
export function MarkdownPreview({
  text,
  className = "",
}: MarkdownPreviewProps) {
  return (
    <div className={`markdown-preview ${className}`}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        skipHtml
        urlTransform={defaultUrlTransform}
        components={{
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
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}
