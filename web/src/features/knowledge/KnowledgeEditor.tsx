import { useId, useState } from "react";
import {
  Button,
  Feedback,
  Field,
  FormDialog,
  Input,
  Textarea,
} from "../../components/ui";
import { useMutation } from "../../hooks/useRequest";
import { knowledgeApi, type KnowledgeBase, type KnowledgeArticle } from "./api";

export type EditorTarget =
  | { kind: "base"; item?: KnowledgeBase }
  | { kind: "article"; baseId: string; item?: KnowledgeArticle };
export function KnowledgeEditor({
  target,
  onClose,
  onSaved,
}: {
  target: EditorTarget;
  onClose: () => void;
  onSaved: () => void;
}) {
  const article = target.kind === "article" ? target.item : undefined;
  const base = target.kind === "base" ? target.item : undefined;
  const [name, setName] = useState(article?.question ?? base?.name ?? "");
  const [body, setBody] = useState(article?.answer ?? base?.description ?? "");
  const [source, setSource] = useState(article?.source ?? "");
  const [aliases, setAliases] = useState(article?.aliases.join("\n") ?? "");
  const mutation = useMutation();
  const id = useId();
  const editingArticle = target.kind === "article";
  const dirty =
    name !== (article?.question ?? base?.name ?? "") ||
    body !== (article?.answer ?? base?.description ?? "") ||
    source !== (article?.source ?? "") ||
    aliases !== (article?.aliases.join("\n") ?? "");
  const save = () => {
    void mutation.run(async () => {
      if (target.kind === "base")
        await knowledgeApi.saveBase(
          { name: name.trim(), description: body.trim() },
          target.item,
        );
      else
        await knowledgeApi.saveArticle(
          target.baseId,
          {
            question: name.trim(),
            answer: body.trim(),
            source: source.trim(),
            aliases: [
              ...new Set(
                aliases
                  .split("\n")
                  .map((s) => s.trim())
                  .filter(Boolean),
              ),
            ],
          },
          target.item,
        );
      onSaved();
    });
  };
  return (
    <FormDialog
      open
      onClose={onClose}
      title={
        (target.item ? "编辑" : "新建") +
        (editingArticle ? "知识条目" : "知识库")
      }
      dirty={dirty}
      pending={mutation.pending}
      footer={
        <Button
          type="submit"
          form={id}
          variant="primary"
          disabled={
            mutation.pending || !name.trim() || (editingArticle && !body.trim())
          }
        >
          保存
        </Button>
      }
    >
      <form
        id={id}
        className="form-stack"
        onSubmit={(e) => {
          e.preventDefault();
          save();
        }}
      >
        <Field label={editingArticle ? "标准问题" : "知识库名称"}>
          <Input
            required
            maxLength={editingArticle ? 500 : 120}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </Field>
        <Field label={editingArticle ? "答复内容" : "说明"}>
          <Textarea
            maxLength={editingArticle ? 8000 : 2000}
            required={editingArticle}
            rows={editingArticle ? 5 : 3}
            value={body}
            onChange={(e) => setBody(e.target.value)}
          />
        </Field>
        {editingArticle && (
          <>
            <Field label="相似问法" help="每行填写一种可匹配的问法。">
              <Textarea
                rows={3}
                value={aliases}
                onChange={(e) => setAliases(e.target.value)}
              />
            </Field>
            <Field label="资料来源">
              <Input
                maxLength={1000}
                value={source}
                placeholder="文档名称、章节或原文地址"
                onChange={(e) => setSource(e.target.value)}
              />
            </Field>
          </>
        )}
        <Feedback placement="inline" error={mutation.error} />
      </form>
    </FormDialog>
  );
}
