/** 知识库管理入口。健康探测与目录元数据独立，断连时不发送内容请求。 */
import { useCallback, useState } from "react";
import { BookOpen, Plus, RefreshCw, Trash2 } from "lucide-react";
import {
  Button,
  ConfirmationDialog,
  IconButton,
  Loading,
  PageHeader,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { SpaceBrowser } from "./SpaceBrowser";
import { SpaceEditor } from "./SpaceEditor";
import { spaceApi, SpaceLimits, type Space } from "./spaceApi";
import "./workspace.css";

export default function KnowledgeWorkspace() {
  const { can } = useAuth();
  if (!can("read")) return <p role="status">当前账号无知识库读取权限。</p>;
  return <Workspace writable={can("connections.manage")} />;
}

function Workspace({ writable }: { writable: boolean }) {
  const health = useRequest(spaceApi.health);
  const [page, setPage] = useState(0);
  const catalog = useRequest(
    useCallback((signal: AbortSignal) => spaceApi.spaces(page, signal), [page]),
  );
  const [selection, setSelection] = useState("");
  const [creating, setCreating] = useState(false);
  const [confirmation, setConfirmation] = useState<"delete" | "toggle">();
  const spaces = catalog.data?.items;
  const current = spaces?.find((item) => item.id === selection) ?? spaces?.[0];
  const ready = health.data?.status === "ready";
  function created(space: Space) {
    setCreating(false);
    setSelection(space.id);
    if (page === 0) catalog.reload();
    setPage(0);
  }
  function refresh() {
    health.reload();
    catalog.reload();
  }
  async function confirm(space: Space) {
    if (confirmation === "delete") {
      await spaceApi.remove(space);
      setSelection("");
      if (spaces?.length === 1 && page > 0) {
        setPage(page - 1);
        return;
      }
    } else await spaceApi.toggle(space);
    catalog.reload();
  }
  return (
    <div className="ov-workspace">
      <PageHeader
        title="知识库管理"
        actions={
          <>
            <span role="status" className="ov-status" data-ready={ready}>
              {health.loading
                ? "正在连接…"
                : health.data?.message || health.error}
            </span>
            <IconButton label="重新检查连接" onClick={refresh} variant="quiet">
              <RefreshCw size={16} />
            </IconButton>
            {writable && (
              <Button
                variant="primary"
                disabled={!ready}
                icon={<Plus size={15} />}
                onClick={() => setCreating(true)}
              >
                新建知识库
              </Button>
            )}
          </>
        }
      />
      {!ready && !health.loading && (
        <section className="ov-guide">
          <h2>连接 OpenViking</h2>
          <p>
            管理员需先启动知识服务，配置模型和向量服务，再为当前租户绑定账号。配置生效后，点击上方的重新检查连接。
          </p>
          <p className="ov-hint">
            部署步骤见项目文档
            docs/knowledge-openviking.md。请勿在此页面输入服务密钥。
          </p>
        </section>
      )}
      {catalog.error && <p role="alert">{catalog.error}</p>}
      <div className="ov-grid">
        <section className="ov-spaces" aria-label="知识库列表">
          <header className="ov-toolbar">
            <h2>知识库</h2>
            <span className="muted">{catalog.data?.total}</span>
          </header>
          {catalog.loading && <Loading loading />}
          {spaces?.map((space) => (
            <Button
              className="ov-node"
              variant="quiet"
              key={space.id}
              aria-pressed={current?.id === space.id}
              icon={<BookOpen size={16} />}
              onClick={() => setSelection(space.id)}
            >
              <span>
                {space.name}
                {!space.enabled && "（已停用）"}
              </span>
            </Button>
          ))}
          {spaces?.length === 0 && <p className="ov-hint">还没有知识库。</p>}
          {(page > 0 || (catalog.data?.total ?? 0) > SpaceLimits.page) && (
            <div className="ov-toolbar">
              <Button disabled={!page} onClick={() => setPage(page - 1)}>
                上一页
              </Button>
              <Button
                disabled={
                  (page + 1) * SpaceLimits.page >= (catalog.data?.total ?? 0)
                }
                onClick={() => setPage(page + 1)}
              >
                下一页
              </Button>
            </div>
          )}
          {current && (
            <>
              {current.description && (
                <p className="ov-hint">{current.description}</p>
              )}
              {writable && (
                <div className="ov-toolbar ov-actions">
                  <Button
                    variant="quiet"
                    onClick={() => setConfirmation("toggle")}
                  >
                    {current.enabled ? "停用" : "启用"}
                  </Button>
                  <Button
                    variant="quiet"
                    disabled={!ready}
                    icon={<Trash2 size={14} />}
                    onClick={() => setConfirmation("delete")}
                  >
                    删除库
                  </Button>
                </div>
              )}
              <ConfirmationDialog
                open={Boolean(confirmation)}
                contextKey={current.id + current.revision}
                onClose={() => setConfirmation(undefined)}
                title={
                  confirmation === "delete" ? "删除知识库" : "更改知识库状态"
                }
                confirmLabel={
                  confirmation === "delete" ? "确认删除" : "确认更改"
                }
                description={`「${current.name}」修订 ${current.revision}。${confirmation === "delete" ? "撤销所有 Agent 访问并永久删除远端文档。" : "启停立即影响已发布 Agent 的访问权限。"}`}
                onConfirm={() => confirm(current)}
              />
            </>
          )}
        </section>
        {current && ready && current.enabled && (
          <SpaceBrowser space={current} key={current.id} writable={writable} />
        )}
        {current && !current.enabled && (
          <p className="ov-hint">此库已停用，启用后可查看文档。</p>
        )}
        {ready && spaces?.length === 0 && (
          <section className="ov-guide">
            <h2>准备第一份知识文档</h2>
            <p>
              新建知识库，再上传手册或输入常见问题。处理完成后，可以用客户的提问测试检索。
            </p>
          </section>
        )}
      </div>
      {creating && (
        <SpaceEditor
          target={{ kind: "space", created }}
          close={() => setCreating(false)}
        />
      )}
    </div>
  );
}
