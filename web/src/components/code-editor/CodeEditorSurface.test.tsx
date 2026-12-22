/** 真实CodeMirror状态验证文件隔离/撤销和权限；不以Textarea替身冒充编辑器。 */
import { afterEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { useState } from "react";
import { EditorView } from "@codemirror/view";
import { EditorState } from "@codemirror/state";
import { undo } from "@codemirror/commands";
import { CodeEditorSurface } from "./CodeEditorSurface";

afterEach(cleanup);

function editor(): EditorView {
  const view = EditorView.findFromDOM(
    screen.getByRole("textbox", { name: "代码内容" }),
  );
  if (!view) throw new Error("真实编辑器未挂载");
  return view;
}

it("切文件只有一个View并保留各自撤销，外部草稿回写不重复写入", () => {
  const changes = vi.fn();
  function Workspace() {
    const [path, setPath] = useState("main.py");
    const [files, setFiles] = useState<Record<string, string>>({
      "main.py": "original",
      "ref.txt": "reference",
    });
    return (
      <>
        <button
          onClick={() => setPath(path === "main.py" ? "ref.txt" : "main.py")}
        >
          切文件
        </button>
        <CodeEditorSurface
          documentId={path}
          value={files[path]}
          documentIds={Object.keys(files)}
          language="plaintext"
          label="代码内容"
          onChange={(value, id) => {
            changes(id, value);
            setFiles((before) => ({ ...before, [id]: value }));
          }}
        />
      </>
    );
  }
  const destroy = vi.spyOn(EditorView.prototype, "destroy");
  const { unmount } = render(<Workspace />);
  const initial = editor();
  act(() =>
    initial.dispatch({
      changes: { from: initial.state.doc.length, insert: " edited" },
      userEvent: "input.type",
    }),
  );
  expect(changes).toHaveBeenCalledExactlyOnceWith("main.py", "original edited");
  fireEvent.click(screen.getByRole("button", { name: "切文件" }));
  expect(editor()).toBe(initial);
  expect(editor().state.doc.toString()).toBe("reference");
  fireEvent.click(screen.getByRole("button", { name: "切文件" }));
  expect(editor().state.doc.toString()).toBe("original edited");
  act(() => {
    undo(editor());
  });
  expect(editor().state.doc.toString()).toBe("original");
  expect(document.querySelectorAll(".cm-editor")).toHaveLength(1);
  unmount();
  expect(destroy).toHaveBeenCalledTimes(1);
  destroy.mockRestore();
});

it("只读变更同步配置editable和readOnly，不触发保存快捷键", () => {
  const save = vi.fn();
  const { rerender } = render(
    <CodeEditorSurface
      documentId="main"
      value="text"
      language="plaintext"
      label="代码内容"
      onSaveRequest={save}
    />,
  );
  fireEvent.keyDown(screen.getByRole("textbox", { name: "代码内容" }), {
    key: "s",
    ctrlKey: true,
  });
  expect(save).toHaveBeenCalledTimes(1);
  rerender(
    <CodeEditorSurface
      documentId="main"
      value="text"
      language="plaintext"
      label="代码内容"
      readOnly
      onSaveRequest={save}
    />,
  );
  expect(editor().state.facet(EditorState.readOnly)).toBe(true);
  expect(editor().contentDOM).toHaveAttribute("contenteditable", "false");
  fireEvent.keyDown(editor().contentDOM, { key: "s", ctrlKey: true });
  expect(save).toHaveBeenCalledTimes(1);
});
