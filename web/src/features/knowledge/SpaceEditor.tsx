/** 新建和上传共用受保护表单。校验失败保留草稿，文件在本地严格按 UTF-8 解码。 */
import { useId, useState, type FormEvent } from "react";
import {
  FormDialog,
  Button,
  Field,
  Input,
  Textarea,
  Feedback,
} from "../../components/ui";
import { useMutation } from "../../hooks/useRequest";
import { spaceApi, SpaceLimits, type Space } from "./spaceApi";

type Target =
  | { kind: "space"; created: (space: Space) => void }
  | {
      kind: "upload" | "write";
      space: Space;
      path: string;
      imported: (message: string) => void;
    };
interface EditorProps {
  target: Target;
  close: () => void;
}
const titles = { space: "新建知识库", upload: "上传文档", write: "新建文档" };

async function readText(file: File) {
  if (file.size > SpaceLimits.bytes) throw new Error("文件不能超过 256 KiB。");
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(
      await file.arrayBuffer(),
    );
  } catch {
    throw new Error("请选择 UTF-8 编码的 Markdown 或纯文本文件。");
  }
}

export function SpaceEditor({ target, close }: EditorProps) {
  const [name, setName] = useState("");
  const [text, setText] = useState("");
  const [file, setFile] = useState<File>();
  const [error, setError] = useState("");
  const { run, pending, error: requestError } = useMutation();
  const form = useId();
  const title = titles[target.kind];
  const isSpace = target.kind === "space";
  const upload = target.kind === "upload";
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const filename = upload ? (file?.name ?? "") : name.trim();
    if (!filename) return setError(upload ? "请选择文件。" : "请填写名称。");
    if (!isSpace && !/\.(md|txt|markdown)$/i.test(filename))
      return setError("文件名须以 .md、.markdown 或 .txt 结尾。");
    setError("");
    void run(async () => {
      if (isSpace) {
        target.created(await spaceApi.create(filename, text));
        return;
      }
      const content = file ? await readText(file) : text;
      if (
        !content.trim() ||
        new TextEncoder().encode(content).byteLength > SpaceLimits.bytes
      )
        throw new Error("请提供非空的 256 KiB 以内文本。");
      const result = await spaceApi.upload(target.space.id, {
        filename,
        content,
        path: target.path,
      });
      const messages = {
        indexed: "文档已索引。打开同名目录可查看解析后的文件。",
        pending: "已接收，索引尚未确认。请稍后刷新目录。",
        failed: "索引处理失败，请先核对目录和模型配置。",
      };
      target.imported(messages[result.state]);
    });
  };
  return (
    <FormDialog
      open
      title={title}
      onClose={close}
      dirty={Boolean(name || text || file)}
      pending={pending}
      description={
        isSpace
          ? "为团队创建独立的文档空间。"
          : "只支持 UTF-8 文本与 Markdown，单个文件最多 256 KiB。"
      }
      footer={
        <Button form={form} type="submit" variant="primary" loading={pending}>
          {pending && !isSpace ? "正在处理索引" : title}
        </Button>
      }
    >
      <form id={form} aria-label={title} noValidate onSubmit={submit}>
        {upload ? (
          <Field label="选择文件" error={error}>
            <Input
              type="file"
              accept=".md,.markdown,.txt"
              disabled={pending}
              onChange={(event) => setFile(event.target.files?.[0])}
            />
          </Field>
        ) : (
          <>
            <Field label={isSpace ? "知识库名称" : "文件名"} error={error}>
              <Input
                disabled={pending}
                value={name}
                maxLength={120}
                onChange={(event) => setName(event.target.value)}
                placeholder={isSpace ? "例如，客服手册" : "例如，订单指南.md"}
              />
            </Field>
            <Field label={isSpace ? "简介（选填）" : "文档正文"}>
              <Textarea
                disabled={pending}
                rows={isSpace ? 3 : 10}
                maxLength={isSpace ? 2000 : SpaceLimits.bytes}
                value={text}
                onChange={(event) => setText(event.target.value)}
              />
            </Field>
          </>
        )}
        <Feedback placement="inline" error={requestError} />
      </form>
    </FormDialog>
  );
}
