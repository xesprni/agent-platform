/** 一个可见EditorView复用有界文件状态；切文件保留撤销、选择与滚动，不重复替换输入。 */
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  Annotation,
  Compartment,
  EditorState,
  Transaction,
} from "@codemirror/state";
import {
  EditorView,
  drawSelection,
  highlightActiveLine,
  keymap,
  lineNumbers,
} from "@codemirror/view";
import {
  bracketMatching,
  HighlightStyle,
  foldGutter,
  syntaxHighlighting,
} from "@codemirror/language";
import { defaultKeymap, history, historyKeymap } from "@codemirror/commands";
import { openSearchPanel, searchKeymap } from "@codemirror/search";
import { Search, WrapText } from "lucide-react";
import { Button, IconButton } from "../Button";
import { loadCodeLanguage } from "./languages";
import type { CodeEditorProps } from "./types";
import { tags } from "@lezer/highlight";
import { useTheme, type ResolvedTheme } from "../../theme/ThemeProvider";

/** 语法颜色使用同一主题 token；dark facet 同时调整 CodeMirror 原生搜索与选区。 */
function editorAppearance(theme: ResolvedTheme) {
  return [
    EditorView.theme(
      {
        "&": { color: "var(--text)", backgroundColor: "var(--surface)" },
        ".cm-selectionBackground, &.cm-focused .cm-selectionBackground": {
          backgroundColor: "var(--selection)",
        },
        ".cm-cursor": { borderLeftColor: "var(--text)" },
        ".cm-panels": {
          color: "var(--text)",
          backgroundColor: "var(--surface-subtle)",
        },
        ".cm-searchMatch": {
          backgroundColor: "var(--warning-subtle)",
          outline: "1px solid var(--warning)",
        },
      },
      { dark: theme === "dark" },
    ),
    syntaxHighlighting(
      HighlightStyle.define([
        {
          tag: [tags.keyword, tags.bool, tags.null],
          color: "var(--json-literal)",
        },
        {
          tag: [tags.string, tags.special(tags.string)],
          color: "var(--json-string)",
        },
        { tag: [tags.number, tags.literal], color: "var(--json-number)" },
        {
          tag: [tags.propertyName, tags.attributeName, tags.typeName],
          color: "var(--json-key)",
        },
        { tag: tags.comment, color: "var(--muted)", fontStyle: "italic" },
        { tag: [tags.heading, tags.strong], fontWeight: "bold" },
        { tag: tags.link, color: "var(--info)", textDecoration: "underline" },
      ]),
    ),
  ];
}

const appearances = {
  light: editorAppearance("light"),
  dark: editorAppearance("dark"),
};
const externalChange = Annotation.define<boolean>();
class EditorLimits {
  static readonly MAX_CACHED_DOCUMENTS = 64;
}
interface CachedDocument {
  state: EditorState;
  top: number;
  left: number;
}

export function CodeEditorSurface(props: CodeEditorProps) {
  const { resolvedTheme } = useTheme();
  const currentTheme = useRef(resolvedTheme);
  currentTheme.current = resolvedTheme;
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<EditorView>();
  const documents = useRef(new Map<string, CachedDocument>());
  const lastEmittedRef = useRef<string>();
  const activeId = useRef(props.documentId);
  const current = useRef(props);
  current.current = props;
  const [wrap, setWrap] = useState(true);
  const [position, setPosition] = useState({ line: 1, column: 1 });
  const [languageError, setLanguageError] = useState(false);
  const [languageAttempt, setLanguageAttempt] = useState(0);
  const compartments = useMemo(
    () => ({
      language: new Compartment(),
      access: new Compartment(),
      wrap: new Compartment(),
      appearance: new Compartment(),
    }),
    [],
  );
  const makeAccess = (readOnly: boolean) => [
    EditorState.readOnly.of(readOnly),
    EditorView.editable.of(!readOnly),
  ];

  const createState = useCallback(
    (value: string) =>
      EditorState.create({
        doc: value,
        extensions: [
          lineNumbers(),
          foldGutter(),
          history(),
          drawSelection(),
          highlightActiveLine(),
          bracketMatching(),
          compartments.appearance.of(appearances[currentTheme.current]),
          compartments.language.of([]),
          compartments.access.of(makeAccess(Boolean(current.current.readOnly))),
          compartments.wrap.of(EditorView.lineWrapping),
          EditorView.contentAttributes.of({
            "aria-label": current.current.label,
            spellcheck: "false",
          }),
          keymap.of([
            {
              key: "Mod-s",
              run: () => {
                if (!current.current.readOnly)
                  current.current.onSaveRequest?.();
                return true;
              },
            },
            ...defaultKeymap,
            ...historyKeymap,
            ...searchKeymap,
          ]),
          EditorView.updateListener.of((update) => {
            if (
              update.docChanged &&
              !current.current.readOnly &&
              !update.transactions.some((item) =>
                item.annotation(externalChange),
              )
            ) {
              const text = update.state.doc.toString();
              lastEmittedRef.current = text;
              current.current.onChange?.(text, activeId.current);
            }
            if (update.docChanged || update.selectionSet) {
              const at = update.state.selection.main.head;
              const line = update.state.doc.lineAt(at);
              setPosition({ line: line.number, column: at - line.from + 1 });
            }
          }),
        ],
      }),
    [compartments],
  );

  useLayoutEffect(() => {
    if (!host.current) return;
    const editor = new EditorView({
      state: createState(current.current.value),
      parent: host.current,
    });
    const cache = documents.current;
    view.current = editor;
    activeId.current = current.current.documentId;
    return () => {
      editor.destroy();
      view.current = undefined;
      cache.clear();
    };
  }, [createState]);

  useLayoutEffect(() => {
    const editor = view.current;
    if (!editor) return;
    if (activeId.current !== props.documentId) {
      lastEmittedRef.current = undefined;
      documents.current.set(activeId.current, {
        state: editor.state,
        top: editor.scrollDOM.scrollTop,
        left: editor.scrollDOM.scrollLeft,
      });
      const cached = documents.current.get(props.documentId);
      const state = cached?.state ?? createState(props.value);
      activeId.current = props.documentId;
      editor.setState(state);
      editor.scrollDOM.scrollTop = cached?.top ?? 0;
      editor.scrollDOM.scrollLeft = cached?.left ?? 0;
      const at = state.selection.main.head;
      const line = state.doc.lineAt(at);
      setPosition({ line: line.number, column: at - line.from + 1 });
    }
    // 外部覆写和跨文档恢复仍需核对实际正文，受控输入回流直接复用已发出的文本。
    if (lastEmittedRef.current === props.value) return;
    lastEmittedRef.current = undefined;
    if (editor.state.doc.toString() !== props.value)
      editor.dispatch({
        changes: { from: 0, to: editor.state.doc.length, insert: props.value },
        annotations: [
          externalChange.of(true),
          Transaction.addToHistory.of(false),
        ],
      });
  }, [props.documentId, props.value, createState]);

  useLayoutEffect(() => {
    const allowed = props.documentIds ? new Set(props.documentIds) : undefined;
    for (const key of documents.current.keys())
      if (allowed && !allowed.has(key)) documents.current.delete(key);
    while (documents.current.size > EditorLimits.MAX_CACHED_DOCUMENTS) {
      const oldest = [...documents.current.keys()].find(
        (key) => key !== props.documentId,
      );
      if (!oldest) break;
      documents.current.delete(oldest);
    }
  }, [props.documentIds, props.documentId]);

  useLayoutEffect(() => {
    view.current?.contentDOM.setAttribute("aria-label", props.label);
  }, [props.documentId, props.label]);

  // 恢复历史文档时各隔间可能保留当时的设置，切文档需重新应用当前配置。
  useLayoutEffect(() => {
    view.current?.dispatch({
      effects: compartments.access.reconfigure(
        makeAccess(Boolean(props.readOnly)),
      ),
    });
  }, [compartments, props.documentId, props.readOnly]);
  useLayoutEffect(() => {
    view.current?.dispatch({
      effects: compartments.wrap.reconfigure(
        wrap ? EditorView.lineWrapping : [],
      ),
    });
  }, [compartments, props.documentId, wrap]);
  useLayoutEffect(() => {
    view.current?.dispatch({
      effects: compartments.appearance.reconfigure(appearances[resolvedTheme]),
    });
  }, [compartments, props.documentId, resolvedTheme]);

  useEffect(() => {
    let alive = true;
    setLanguageError(false);
    void loadCodeLanguage(props.language)
      .then((extension) => {
        if (alive)
          view.current?.dispatch({
            effects: compartments.language.reconfigure(extension),
          });
      })
      .catch(() => {
        if (alive) setLanguageError(true);
      });
    return () => {
      alive = false;
    };
  }, [props.language, props.documentId, compartments, languageAttempt]);

  return (
    <div className="code-editor" data-readonly={props.readOnly || undefined}>
      <div className="code-editor__tools">
        <span className="muted">
          {props.language === "plaintext" ? "纯文本" : props.language}
        </span>
        <span className="code-editor__tool-actions">
          <IconButton
            label="查找文本"
            variant="quiet"
            onClick={() => {
              if (view.current) openSearchPanel(view.current);
            }}
          >
            <Search size={14} />
          </IconButton>
          <IconButton
            label={wrap ? "关闭自动换行" : "开启自动换行"}
            aria-pressed={wrap}
            variant="quiet"
            onClick={() => setWrap((value) => !value)}
          >
            <WrapText size={14} />
          </IconButton>
        </span>
      </div>
      {languageError && (
        <div className="code-editor__loading" role="status">
          语法高亮未加载，文本仍可编辑。
          <Button
            variant="quiet"
            onClick={() => setLanguageAttempt((value) => value + 1)}
          >
            重试高亮
          </Button>
        </div>
      )}
      <div className="code-editor__host" ref={host} />
      <div className="code-editor__status">
        <span>
          第 {position.line} 行，第 {position.column} 列
        </span>
        <span>{props.readOnly ? "只读" : "可编辑"} · UTF-8</span>
      </div>
    </div>
  );
}
