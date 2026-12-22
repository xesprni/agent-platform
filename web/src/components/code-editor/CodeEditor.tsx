/** 编辑器模块加载失败时保留父草稿，并允许使用共享文本框继续编辑。 */
import { useEffect, useState, type ComponentType } from "react";
import { Button } from "../Button";
import { Textarea } from "../controls";
import type { CodeEditorProps } from "./types";
import "./code-editor.css";

export type { CodeEditorProps, CodeLanguage } from "./types";
export { codeLanguage } from "./types";

export function CodeEditor(props: CodeEditorProps) {
  const [Surface, setSurface] = useState<ComponentType<CodeEditorProps>>();
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let current = true;
    setFailed(false);
    void import("./CodeEditorSurface")
      .then((module) => {
        if (current) setSurface(() => module.CodeEditorSurface);
      })
      .catch(() => {
        if (current) setFailed(true);
      });
    return () => {
      current = false;
    };
  }, [attempt]);
  if (Surface) return <Surface {...props} />;
  return (
    <div className="code-editor code-editor--fallback">
      <div className="code-editor__loading" role={failed ? "alert" : "status"}>
        {failed
          ? "代码编辑器暂不可用，文本仍可继续编辑。"
          : "正在加载代码编辑器…"}
        {failed && (
          <Button onClick={() => setAttempt((value) => value + 1)}>
            重试加载
          </Button>
        )}
      </div>
      <Textarea
        aria-label={props.label}
        value={props.value}
        readOnly={props.readOnly}
        onChange={(event) => {
          if (!props.readOnly)
            props.onChange?.(event.target.value, props.documentId);
        }}
        onKeyDown={(event) => {
          if (
            (event.metaKey || event.ctrlKey) &&
            event.key.toLowerCase() === "s"
          ) {
            event.preventDefault();
            if (!props.readOnly) props.onSaveRequest?.();
          }
        }}
        rows={14}
        spellCheck={false}
      />
    </div>
  );
}
