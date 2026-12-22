/** jsdom只验证真实编辑器状态，不声称具有浏览器排版；Range几何使用空测量。 */
import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { EditorView } from "@codemirror/view";
import { expect } from "vitest";

export function installCodeEditorMeasurements(): void {
  if (!Range.prototype.getClientRects)
    Object.defineProperty(Range.prototype, "getClientRects", {
      configurable: true,
      value: () => [],
    });
  if (!Range.prototype.getBoundingClientRect)
    Object.defineProperty(Range.prototype, "getBoundingClientRect", {
      configurable: true,
      value: () => new DOMRect(),
    });
}

/** 等待真实CodeMirror挂载，派发标准输入事务；不是替换编辑器的业务替身。 */
export async function replaceCodeEditorText(
  label: string,
  value: string,
): Promise<void> {
  installCodeEditorMeasurements();
  await waitFor(() =>
    expect(screen.getByLabelText(label)).toHaveAttribute("contenteditable"),
  );
  const view = EditorView.findFromDOM(screen.getByLabelText(label));
  if (!view) throw new Error("真实CodeMirror未挂载");
  act(() =>
    view.dispatch({
      changes: { from: 0, to: view.state.doc.length, insert: value },
      userEvent: "input.type",
    }),
  );
}

export function readCodeEditorText(label: string): string {
  const control = screen.getByLabelText(label);
  if (control instanceof HTMLTextAreaElement) return control.value;
  const view = EditorView.findFromDOM(control);
  if (!view) throw new Error("真实CodeMirror未挂载");
  return view.state.doc.toString();
}

export function pressCodeEditorSave(label: string): void {
  fireEvent.keyDown(screen.getByLabelText(label), { key: "s", ctrlKey: true });
}
