import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { RefreshCw } from "lucide-react";
import {
  Button,
  Drawer,
  ConfirmationDialog,
  Field,
  IconButton,
  Input,
  Loading,
  PageHeader,
  Pagination,
  WorkspaceFrame,
} from "../../components/ui";
import { useAuth } from "../auth/AuthProvider";
import { usePagination } from "../../hooks/usePagination";
import { useRequest } from "../../hooks/useRequest";
import { knowledgeApi, type KnowledgeBase, type KnowledgeArticle } from "./api";
import { KnowledgeEditor, type EditorTarget } from "./KnowledgeEditor";
import { KnowledgePreview } from "./KnowledgePreview";
import "./knowledge.css";

import { KnowledgeTable, type Row, type Confirmation } from "./KnowledgeTable";

export default function KnowledgeDirectory() {
  const { id } = useParams();
  const auth = useAuth();
  if (!auth.can("read")) return <p role="status">当前账号无知识库读取权限。</p>;
  return id ? <KnowledgeLibrary key={id} id={id} /> : <Directory />;
}
function KnowledgeLibrary({ id }: { id: string }) {
  const [params] = useSearchParams();
  const rawRevision = params.get("revision");
  const revision =
    rawRevision && /^[1-9]\d*$/.test(rawRevision)
      ? Number(rawRevision)
      : undefined;
  if (rawRevision !== null && !Number.isSafeInteger(revision))
    return <p role="alert">无效的知识库修订。</p>;
  return (
    <Directory key={revision ?? "latest"} baseId={id} revision={revision} />
  );
}

function Directory({
  baseId,
  revision,
}: {
  baseId?: string;
  revision?: number;
}) {
  const editable =
    useAuth().can("connections.manage") && revision === undefined;
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const [filter, setFilter] = useState(""),
    [q, setQ] = useState("");
  // 目录按库与修订挂载，翻页复用当前库元数据，写入或手动刷新时重新并发读取。
  const [base, setBase] = useState<KnowledgeBase>();
  const refreshBase = useRef(true);
  const rows = useRequest<{ items: Row[]; total: number }>(
    useCallback(
      async (signal: AbortSignal) => {
        const options = { page, pageSize, q, revision };
        if (!baseId) return knowledgeApi.bases(options, signal);
        if (!refreshBase.current)
          return knowledgeApi.articles(baseId, options, signal);
        const [metadata, result] = await Promise.all([
          knowledgeApi.base(baseId, signal),
          knowledgeApi.articles(baseId, options, signal).then(
            (rows) => ({ rows }),
            (error: unknown) => ({ error }),
          ),
        ]);
        if (!signal.aborted) {
          setBase(metadata);
          refreshBase.current = false;
        }
        if ("error" in result) throw result.error;
        return result.rows;
      },
      [baseId, page, pageSize, q, revision],
    ),
    {
      keepPreviousData: true,
      previousDataKey: JSON.stringify([baseId, revision, q]),
    },
  );
  const total = rows.data?.total;
  useEffect(() => {
    if (
      !rows.loading &&
      total !== undefined &&
      page > 0 &&
      page * pageSize >= total
    )
      setPage(Math.max(0, Math.ceil(total / pageSize) - 1));
  }, [total, page, pageSize, setPage, rows.loading]);
  const [editor, setEditor] = useState<EditorTarget>();
  const [preview, setPreview] = useState(false);
  const [confirm, setConfirm] = useState<Confirmation>();
  const [detail, setDetail] = useState<KnowledgeArticle>();
  const requestEdit = (row?: Row) => {
    if (baseId)
      setEditor({
        kind: "article",
        baseId,
        item: row && "question" in row ? row : undefined,
      });
    else
      setEditor({ kind: "base", item: row && "name" in row ? row : undefined });
  };
  const reload = () => {
    refreshBase.current = true;
    rows.reload();
  };
  const mutate = async () => {
    if (!confirm) return;
    const { item, action } = confirm;
    if ("question" in item && baseId) {
      if (action === "delete") await knowledgeApi.deleteArticle(baseId, item);
      else
        await knowledgeApi.saveArticle(
          baseId,
          { enabled: !item.enabled },
          item,
        );
    } else if ("name" in item) {
      if (action === "delete") await knowledgeApi.deleteBase(item);
      else await knowledgeApi.saveBase({ enabled: !item.enabled }, item);
    }
    reload();
  };
  if (baseId && !base) return <Loading {...rows} retry={reload} />;
  const operation =
    confirm?.action === "delete"
      ? "删除"
      : confirm?.item.enabled
        ? "停止"
        : "启用";
  const object = base ? "知识条目" : "知识库";
  const title = base?.name ?? "历史 Workflow 问答库";
  return (
    <WorkspaceFrame
      label={title}
      header={
        <PageHeader
          title={title}
          description={
            base
              ? base.description || undefined
              : "保留固定修订的客服答复和引用。新文档请在知识库管理中导入 OpenViking。"
          }
          actions={
            <>
              {base && (
                <>
                  <Link className="ui-button" to="/knowledge-bases">
                    返回知识库
                  </Link>
                  <Button
                    disabled={!base.enabled}
                    onClick={() => setPreview(true)}
                  >
                    检索预览
                  </Button>
                </>
              )}
              {!base && <Link className="ui-button" to="/knowledge">打开知识库管理</Link>}
              {editable && base && (
                <Button variant="primary" onClick={() => requestEdit()}>
                  新建{object}
                </Button>
              )}
            </>
          }
        />
      }
      toolbar={
        <form
          className="list-filters kb-toolbar"
          aria-label={`${object}筛选`}
          onSubmit={(e) => {
            e.preventDefault();
            setPage(0);
            setQ(filter.trim());
          }}
        >
          <Field label={base ? "问题关键词" : "知识库名称"}>
            <Input
              maxLength={500}
              type="search"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            />
          </Field>
          <Button type="submit">搜索</Button>
          <IconButton label="刷新列表" onClick={reload}>
            <RefreshCw size={16} aria-hidden="true" />
          </IconButton>
          {base && (
            <span className="muted">
              {revision ? "固定修订" : "当前修订"} r{revision ?? base.revision}
            </span>
          )}
          {base && revision && (
            <Link to={"/knowledge-bases/" + encodeURIComponent(base.id)}>
              管理当前修订
            </Link>
          )}
        </form>
      }
      footer={
        total !== undefined && (
          <Pagination
            page={page}
            pageSize={pageSize}
            onPageSizeChange={setPageSize}
            total={total}
            onChange={setPage}
          />
        )
      }
    >
      <div className="kb-content">
        <Loading
          {...rows}
          empty={rows.data?.items.length === 0}
          retry={reload}
        />
        {!!rows.data?.items.length && (
          <KnowledgeTable
            base={base}
            items={rows.data.items}
            editable={editable}
            onEdit={requestEdit}
            onConfirm={setConfirm}
            onDetail={setDetail}
          />
        )}
      </div>
      {editor && (
        <KnowledgeEditor
          target={editor}
          onClose={() => setEditor(undefined)}
          onSaved={() => {
            setEditor(undefined);
            reload();
          }}
        />
      )}
      {preview && base && (
        <KnowledgePreview
          base={{ ...base, revision: revision ?? base.revision }}
          onClose={() => setPreview(false)}
        />
      )}
      {detail && (
        <ArticleDetails item={detail} onClose={() => setDetail(undefined)} />
      )}
      {confirm && (
        <ConfirmationDialog
          open
          contextKey={
            confirm.item.id + ":" + confirm.item.revision + ":" + confirm.action
          }
          title={operation + object}
          confirmLabel={"确认" + operation}
          tone={operation === "删除" ? "danger" : "primary"}
          description={
            "确定" +
            operation +
            "「" +
            ("question" in confirm.item
              ? confirm.item.question
              : confirm.item.name) +
            "」？"
          }
          onConfirm={mutate}
          onClose={() => setConfirm(undefined)}
        />
      )}
    </WorkspaceFrame>
  );
}
function ArticleDetails({
  item,
  onClose,
}: {
  item: KnowledgeArticle;
  onClose: () => void;
}) {
  return (
    <Drawer
      open
      onClose={onClose}
      title={item.question}
      size="medium"
      description={"知识条目 · r" + item.revision}
    >
      <div className="kb-result">
        <h3>答复内容</h3>
        <p>{item.answer}</p>
        {!!item.aliases.length && (
          <>
            <h3>相似问法</h3>
            <ul>
              {item.aliases.map((alias) => (
                <li key={alias}>{alias}</li>
              ))}
            </ul>
          </>
        )}
        {item.source && (
          <>
            <h3>资料来源</h3>
            <p>{item.source}</p>
          </>
        )}
      </div>
    </Drawer>
  );
}
