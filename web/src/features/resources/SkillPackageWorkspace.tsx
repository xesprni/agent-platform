/** 技能包编辑/阅读统一工作区：文件切换仅改变选择，保存始终提交父层完整草稿。 */
import { OverlayPresence } from "../../components/overlay/OverlayPresence";
import {
  useEffect,
  useDeferredValue,
  useId,
  useMemo,
  useRef,
  useState,
  type MouseEvent,
} from "react";
import {
  Circle,
  Copy,
  FileCode2,
  FilePlus2,
  FileText,
  Pencil,
  Trash2,
  Braces,
} from "lucide-react";
import {
  Button,
  ConfirmationDialog,
  Feedback,
  Field,
  IconButton,
  Input,
  MarkdownPreview,
  Select,
  Tabs,
  useToast,
} from "../../components/ui";
import { FormDialog } from "../../components/overlay/FormDialog";
import {
  CodeEditor,
  codeLanguage,
} from "../../components/code-editor/CodeEditor";
import {
  resolveSkillReference,
  skillPackageBytes,
  skillPackageFiles,
  skillPackageProblems,
  skillPathProblem,
  SkillPackageLimits,
  utf8Bytes,
  type SkillPackageDraft,
} from "./skillPackage";
import "./skill-package.css";

export interface SkillPackageWorkspaceProps {
  value: SkillPackageDraft;
  documentKey: string;
  readOnly?: boolean;
  initialValue?: SkillPackageDraft;
  onChange?: (value: SkillPackageDraft) => void;
  onSaveRequest?: () => void;
  validationRequested?: number;
}

export function SkillPackageWorkspace({
  value,
  documentKey,
  readOnly = false,
  initialValue,
  onChange,
  onSaveRequest,
  validationRequested = 0,
}: SkillPackageWorkspaceProps) {
  const workspace = useRef<HTMLElement>(null);
  const handledValidation = useRef(0);
  const [selected, setSelected] = useState(SkillPackageLimits.ROOT);
  const [mode, setMode] = useState<"edit" | "preview">(
    readOnly ? "preview" : "edit",
  );
  const [editorVisited, setEditorVisited] = useState(!readOnly);
  const [fileAction, setFileAction] = useState<"create" | "rename">();
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState("");
  const toast = useToast();
  const files = skillPackageFiles(value);
  const active = files.find((file) => file.path === selected) ?? files[0];
  const namespace = (path: string) =>
    `${documentKey}:${encodeURIComponent(path)}`;
  const baselineByPath = useMemo(
    () =>
      new Map(
        initialValue
          ? skillPackageFiles(initialValue).map((file) => [file.path, file])
          : [],
      ),
    [initialValue],
  );
  // 路径已编码，分隔符不会与文件名冲突。正文输入不触发编辑器的文档缓存回收。
  const paths = files.map((file) => encodeURIComponent(file.path)).join(":");
  const documentIds = useMemo(
    () => paths.split(":").map((path) => documentKey + ":" + path),
    [documentKey, paths],
  );
  const isMarkdown = codeLanguage(active.path) === "markdown";
  const deferred = useDeferredValue(value);
  const { problems, packageBytes } = useMemo(() => {
    const packageBytes = skillPackageBytes(deferred);
    return {
      packageBytes,
      problems: skillPackageProblems(deferred, true, packageBytes),
    };
  }, [deferred]);
  const selectedProblems = problems.filter(
    (problem) => !problem.path || problem.path === active.path,
  );
  useEffect(() => {
    if (
      !validationRequested ||
      handledValidation.current === validationRequested
    )
      return;
    handledValidation.current = validationRequested;
    const invalid = skillPackageProblems(value)[0];
    if (!invalid) return;
    setSelected(invalid.path || SkillPackageLimits.ROOT);
    setMode("edit");
    setError(invalid.message);
    const frame = requestAnimationFrame(() =>
      workspace.current
        ?.querySelector<HTMLElement>(".cm-content, textarea")
        ?.focus(),
    );
    return () => cancelAnimationFrame(frame);
  }, [validationRequested, value]);
  const changeText = (text: string, id: string) => {
    if (readOnly) return;
    const path = files.find((file) => namespace(file.path) === id)?.path;
    if (!path) return;
    onChange?.(
      path === SkillPackageLimits.ROOT
        ? { ...value, content: text }
        : {
            ...value,
            files: value.files.map((file) =>
              file.path === path ? { ...file, content: text } : file,
            ),
          },
    );
  };
  const selectFile = (path: string) => {
    setSelected(path);
    if (codeLanguage(path) !== "markdown") setEditorVisited(true);
    setError("");
  };
  const relativeLink = (event: MouseEvent<HTMLDivElement>) => {
    const anchor =
      event.target instanceof Element ? event.target.closest("a") : null;
    const href = anchor?.getAttribute("href");
    if (
      !href ||
      /^[a-z][a-z\d+.-]*:/iu.test(href) ||
      href.startsWith("//") ||
      href.startsWith("#")
    )
      return;
    event.preventDefault();
    const path = resolveSkillReference({
      currentPath: active.path,
      href,
      paths: files.map((file) => file.path),
    });
    if (path) selectFile(path);
    else setError("引用文件不存在或路径超出当前技能包，请检查链接。");
  };
  return (
    <section
      ref={workspace}
      className="skill-package"
      aria-label="技能文件工作区"
    >
      <div className="skill-package__summary">
        <span>
          {files.length} 个文件 · {(packageBytes / 1024).toFixed(1)} KiB
        </span>
        <span className="muted">
          {readOnly ? "固定修订，只读查阅" : "文件修改在保存技能后生效"}
        </span>
      </div>
      <div className="skill-package__layout">
        <nav className="skill-package__files" aria-label="技能文件目录">
          <div className="skill-package__files-heading">
            <strong>文件</strong>
            {!readOnly && (
              <IconButton
                label="新建文件"
                variant="quiet"
                disabled={files.length >= SkillPackageLimits.MAX_FILES}
                onClick={() => setFileAction("create")}
              >
                <FilePlus2 size={14} />
              </IconButton>
            )}
          </div>
          <ul>
            {files.map((file) => {
              const baseline = baselineByPath.get(file.path);
              const changed =
                initialValue &&
                (!baseline || baseline.content !== file.content);
              return (
                <li key={file.path}>
                  <Button
                    variant="quiet"
                    aria-current={
                      active.path === file.path ? "page" : undefined
                    }
                    onClick={() => selectFile(file.path)}
                  >
                    {codeLanguage(file.path) === "markdown" ? (
                      <FileText size={14} aria-hidden="true" />
                    ) : (
                      <FileCode2 size={14} aria-hidden="true" />
                    )}
                    <span>{file.path}</span>
                    {changed && (
                      <span
                        className="skill-package__dirty"
                        aria-label="未保存修改"
                      >
                        <Circle
                          size={6}
                          fill="currentColor"
                          aria-hidden="true"
                        />
                      </span>
                    )}
                  </Button>
                </li>
              );
            })}
          </ul>
        </nav>
        <div className="skill-package__mobile-file">
          <Field label="当前文件">
            <Select
              value={active.path}
              onChange={(event) => selectFile(event.target.value)}
              popupWidth="wide"
            >
              {files.map((file) => (
                <option key={file.path} value={file.path}>
                  {file.path}
                </option>
              ))}
            </Select>
          </Field>
          {!readOnly && (
            <IconButton
              label="新建文件"
              variant="quiet"
              disabled={files.length >= SkillPackageLimits.MAX_FILES}
              onClick={() => setFileAction("create")}
            >
              <FilePlus2 size={16} />
            </IconButton>
          )}
        </div>
        <div className="skill-package__content">
          <div className="skill-package__toolbar">
            <div className="skill-package__file-heading">
              <strong>{active.path}</strong>
              <IconButton
                label="复制文件内容"
                variant="quiet"
                onClick={() => {
                  void navigator.clipboard
                    .writeText(active.content)
                    .then(() =>
                      toast.notify({
                        message: "已复制",
                        key: "skill-file-copy",
                      }),
                    )
                    .catch(() =>
                      setError("复制失败，请在编辑器中选择内容复制。"),
                    );
                }}
              >
                <Copy size={14} />
              </IconButton>
            </div>
            <div className="skill-package__actions">
              {isMarkdown && (
                <Tabs
                  label="Skill 正文视图"
                  value={mode}
                  onChange={(next) => {
                    setMode(next);
                    if (next === "edit") setEditorVisited(true);
                  }}
                  items={[
                    { value: "edit", label: readOnly ? "原文" : "编辑正文" },
                    { value: "preview", label: "预览" },
                  ]}
                />
              )}
              {!readOnly && codeLanguage(active.path) === "json" && (
                <IconButton
                  label="格式化 JSON"
                  variant="quiet"
                  onClick={() => {
                    try {
                      changeText(
                        JSON.stringify(JSON.parse(active.content), null, 2),
                        namespace(active.path),
                      );
                      setError("");
                    } catch {
                      setError("JSON格式无效，原文已保留，请修正后再格式化。");
                    }
                  }}
                >
                  <Braces size={14} />
                </IconButton>
              )}
              {!readOnly && active.path !== SkillPackageLimits.ROOT && (
                <>
                  <IconButton
                    label="重命名文件"
                    variant="quiet"
                    onClick={() => setFileAction("rename")}
                  >
                    <Pencil size={14} />
                  </IconButton>
                  <IconButton
                    label="删除文件"
                    variant="quiet"
                    onClick={() => setDeleting(true)}
                  >
                    <Trash2 size={14} />
                  </IconButton>
                </>
              )}
            </div>
          </div>
          <Feedback
            placement="inline"
            error={
              error ||
              selectedProblems.map((problem) => problem.message).join(" ")
            }
          />
          {isMarkdown && mode === "preview" && (
            <div
              className="skill-package__preview"
              role="region"
              aria-label="Skill 正文预览"
              onClickCapture={relativeLink}
            >
              <MarkdownPreview text={active.content} />
            </div>
          )}
          {(editorVisited || !isMarkdown) && (
            <div hidden={isMarkdown && mode === "preview"}>
              <CodeEditor
                documentId={namespace(active.path)}
                documentIds={documentIds}
                label={
                  active.path === SkillPackageLimits.ROOT
                    ? "Skill 正文（Markdown）"
                    : `文件内容 ${active.path}`
                }
                value={active.content}
                language={codeLanguage(active.path)}
                readOnly={readOnly}
                onChange={changeText}
                onSaveRequest={onSaveRequest}
              />
            </div>
          )}
          <div className="skill-package__footer muted">
            {utf8Bytes(active.content).toLocaleString()} 字节
            {active.path === SkillPackageLimits.ROOT
              ? " · 技能入口"
              : " · 附属文本"}
          </div>
        </div>
      </div>
      {!readOnly && (
        <OverlayPresence>
          {fileAction && (
            <FilePathDialog
              action={fileAction}
              path={fileAction === "rename" ? active.path : ""}
              paths={files.map((file) => file.path)}
              onClose={() => setFileAction(undefined)}
              onApply={(path) => {
                if (readOnly) return;
                onChange?.({
                  ...value,
                  files:
                    fileAction === "create"
                      ? [...value.files, { path, content: "" }]
                      : value.files.map((file) =>
                          file.path === active.path ? { ...file, path } : file,
                        ),
                });
                selectFile(path);
                if (fileAction === "rename")
                  toast.notify("已更新文件名，请检查相关引用，保存后生效。");
                setFileAction(undefined);
              }}
            />
          )}
        </OverlayPresence>
      )}
      <ConfirmationDialog
        open={deleting && !readOnly}
        contextKey={`${documentKey}:${active.path}`}
        title="删除附属文件"
        description={`从当前草稿移除 ${active.path}，保存技能后生效。请同步检查正文中的引用。`}
        confirmLabel="删除文件"
        tone="primary"
        onClose={() => setDeleting(false)}
        onConfirm={async () => {
          if (!readOnly && active.path !== SkillPackageLimits.ROOT) {
            onChange?.({
              ...value,
              files: value.files.filter((file) => file.path !== active.path),
            });
            selectFile(SkillPackageLimits.ROOT);
          }
        }}
      />
    </section>
  );
}

function FilePathDialog({
  action,
  path,
  paths,
  onClose,
  onApply,
}: {
  action: "create" | "rename";
  path: string;
  paths: string[];
  onClose: () => void;
  onApply: (path: string) => void;
}) {
  const [value, setValue] = useState(path);
  const [error, setError] = useState("");
  const id = useId();
  return (
    <FormDialog
      open
      title={action === "create" ? "新建附属文件" : "重命名文件"}
      onClose={onClose}
      footer={
        <Button type="submit" form={id} variant="primary">
          {action === "create" ? "创建文件" : "更新文件名"}
        </Button>
      }
    >
      <form
        id={id}
        onSubmit={(event) => {
          event.preventDefault();
          // Portal只改变DOM位置，React提交事件仍会冒泡到资源父表单。
          // 文件命名只更新包草稿，不能触发资源保存或入口正文校验。
          event.stopPropagation();
          const normalized = value.normalize("NFC");
          const message = skillPathProblem(
            normalized,
            paths.filter((entry) => entry !== path),
          );
          if (message) setError(message);
          else onApply(normalized);
        }}
      >
        <Field
          label="文件路径"
          error={error}
          hint="相对技能根目录，例如 references/说明.md 或 scripts/summary.py。"
        >
          <Input
            autoFocus
            required
            value={value}
            onChange={(event) => {
              setValue(event.target.value);
              setError("");
            }}
          />
        </Field>
      </form>
    </FormDialog>
  );
}
