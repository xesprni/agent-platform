import { useState } from "react";
import {
  Button,
  Drawer,
  Feedback,
  Field,
  Input,
  Status,
} from "../../components/ui";
import { useMutation } from "../../hooks/useRequest";
import { knowledgeApi, type KnowledgeBase, type KnowledgeResult } from "./api";

export function KnowledgePreview({
  base,
  onClose,
}: {
  base: KnowledgeBase;
  onClose: () => void;
}) {
  const [query, setQuery] = useState("");
  const [result, setResult] = useState<KnowledgeResult>();
  const mutation = useMutation();
  return (
    <Drawer
      open
      onClose={onClose}
      title="知识检索预览"
      description={base.name + " · r" + base.revision}
      size="medium"
    >
      <form
        className="form-stack"
        onSubmit={(e) => {
          e.preventDefault();
          setResult(undefined);
          void mutation.run(
            async () =>
              setResult(
                await knowledgeApi.search(base.id, query.trim(), base.revision),
              ),
            "",
          );
        }}
      >
        <Field label="客户问题">
          <Input
            autoFocus
            maxLength={4000}
            value={query}
            required
            disabled={mutation.pending}
            onChange={(e) => {
              setQuery(e.target.value);
              setResult(undefined);
            }}
          />
        </Field>
        <div>
          <Button
            variant="primary"
            type="submit"
            disabled={!query.trim() || mutation.pending}
          >
            {mutation.pending ? "检索中…" : "检索"}
          </Button>
        </div>
      </form>
      <Feedback placement="inline" error={mutation.error} />
      {result && (
        <section className="kb-result" aria-live="polite">
          <Status
            value={result.matched ? "MATCHED" : "NO_MATCH"}
            label={result.matched ? "已命中" : "未命中"}
            tone={result.matched ? "success" : "warning"}
          />
          {result.matched ? (
            <>
              <h3>答复内容</h3>
              <p>{result.answer}</p>
              <h3>引用来源</h3>
              <ul>
                {result.citations.map((c) => (
                  <li key={c.article_id}>
                    <strong>{c.question}</strong>
                    <p>
                      {c.knowledge_base_name} · 知识库 r
                      {c.knowledge_base_revision} · 条目 r{c.article_revision}
                    </p>
                    {c.source && <p>{c.source}</p>}
                  </li>
                ))}
              </ul>
            </>
          ) : (
            <p>
              {result.reason === "AMBIGUOUS"
                ? "多个条目使用了同一问法，可调整相似问法消除歧义。"
                : "没有找到对应问题，可补充条目或相似问法。"}
            </p>
          )}
        </section>
      )}
    </Drawer>
  );
}
