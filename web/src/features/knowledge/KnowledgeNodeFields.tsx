import { DiagnosticText } from "../../components/DebugMode";
import "./knowledge.css";
import { useCallback, useState } from "react";
import { type PolicyNode } from "../../api/contracts";
import {
  Button,
  Drawer,
  Field,
  Input,
  Loading,
  Pagination,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { usePagination } from "../../hooks/usePagination";
import { knowledgeApi, type KnowledgeBase } from "./api";

/** 选择操作显式固定知识库修订，读取旧草稿时保留原引用。 */
export function KnowledgeNodeFields({
  node,
  disabled,
  update,
  inputConfiguredSeparately = false,
}: {
  inputConfiguredSeparately?: boolean;
  node: PolicyNode;
  disabled: boolean;
  update: (patch: Partial<PolicyNode>) => void;
}) {
  const [open, setOpen] = useState(false);
  const ref = node.config.knowledge;
  const current = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        ref?.base_id
          ? knowledgeApi.base(ref.base_id, signal)
          : Promise.resolve(null),
      [ref?.base_id],
    ),
  );
  const onSelect = (item: KnowledgeBase) => {
    update({
      config: {
        ...node.config,
        knowledge: { base_id: item.id, revision: item.revision },
      },
    });
    setOpen(false);
  };
  return (
    <div className="form-stack">
      <div>
        <h4>知识库</h4>
        {ref?.base_id && (
          <p>
            {current.data?.name || ref.base_id} · 固定 r{ref.revision}
            {current.data && !current.data.enabled ? " · 已停止" : ""}
          </p>
        )}
        {current.error && (
          <p role="alert">
            <DiagnosticText value={current.error} />
          </p>
        )}
        <Button disabled={disabled} onClick={() => setOpen(true)}>
          {ref?.base_id ? "更换知识库" : "选择知识库"}
        </Button>
      </div>
      {!inputConfiguredSeparately && (
        <Field
          label="客户问题来源"
          hint="可以使用请求字段或上游节点输出，例如 request.question。"
        >
          <Input
            value={node.bindings.query ?? ""}
            placeholder="request.question"
            disabled={disabled}
            onChange={(e) =>
              update({ bindings: { ...node.bindings, query: e.target.value } })
            }
          />
        </Field>
      )}
      <p className="muted">
        按 matched 选择答复或转人工分支。answer 为命中答复，citations
        包含来源与修订，reason 记录匹配结果。
      </p>
      {open && (
        <KnowledgePicker onClose={() => setOpen(false)} onSelect={onSelect} />
      )}
    </div>
  );
}
function KnowledgePicker({
  onClose,
  onSelect,
}: {
  onClose: () => void;
  onSelect: (base: KnowledgeBase) => void;
}) {
  const [search, setSearch] = useState(""),
    [q, setQ] = useState("");
  const { page, pageSize, setPage, setPageSize } = usePagination();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        knowledgeApi.bases({ page, pageSize, q }, signal),
      [page, pageSize, q],
    ),
  );
  return (
    <Drawer open onClose={onClose} title="选择知识库" size="medium">
      <form
        className="kb-toolbar"
        onSubmit={(e) => {
          e.preventDefault();
          setQ(search.trim());
          setPage(0);
        }}
      >
        <Field label="知识库名称">
          <Input value={search} onChange={(e) => setSearch(e.target.value)} />
        </Field>
        <Button type="submit">搜索</Button>
      </form>
      <Loading
        {...query}
        empty={query.data?.items.length === 0}
        retry={query.reload}
      />
      <div className="workflow-connection-options">
        {query.data?.items.map((item) => (
          <Button
            key={item.id}
            disabled={!item.enabled}
            onClick={() => onSelect(item)}
          >
            <strong>{item.name}</strong>
            <small>
              r{item.revision} · {item.article_count} 条知识
              {item.enabled ? "" : " · 已停止"}
            </small>
          </Button>
        ))}
      </div>
      {query.data && (
        <Pagination
          page={page}
          pageSize={pageSize}
          total={query.data.total}
          onChange={setPage}
          onPageSizeChange={setPageSize}
        />
      )}
    </Drawer>
  );
}
