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
import { Link } from "react-router-dom";
import { ApiError } from "../../api/client";
import { DiagnosticText } from "../../components/DebugMode";
import { reloadConfirmedState, useRequest } from "../../hooks/useRequest";
import { useAuth } from "../auth/AuthProvider";
import { SpaceBrowser } from "./SpaceBrowser";
import { SpaceEditor } from "./SpaceEditor";
import { spaceApi, SpaceLimits, type Space } from "./spaceApi";
import "./workspace.css";

const actions = {
  toggle: {
    title: "更改知识库状态",
    label: "确认更改",
    message: "启停立即影响已发布 Agent 的访问权限。",
  },
  delete: {
    title: "删除知识库",
    label: "确认删除",
    message: "撤销所有 Agent 访问并永久删除远端文档。服务离线时将先撤权。",
  },
  cleanup: {
    title: "重试远端清理",
    label: "确认清理",
    message: "此库已撤权，将再次尝试永久删除远端文档。",
  },
};
export default function KnowledgeWorkspace() {
  const { can } = useAuth();
  if (!can("read")) return <p role="status">当前账号无知识库读取权限。</p>;
  return <Workspace writable={can("connections.manage")} />;
}

function Workspace({ writable }: { writable: boolean }) {
  const health = useRequest(spaceApi.health);
  const [page, setPage] = useState(0);
  const catalog = useRequest(
    useCallback(
      (signal: AbortSignal) => spaceApi.spaces(page, signal, writable),
      [page, writable],
    ),
  );
  const [selection, setSelection] = useState("");
  const [creating, setCreating] = useState(false);
  const [confirmation, setConfirmation] = useState<keyof typeof actions>();
  const [notice, setNotice] = useState("");
  const [changing, setChanging] = useState(false);
  const action = actions[confirmation ?? "toggle"];
  const spaces =
    catalog.loading || catalog.error ? undefined : catalog.data?.items;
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
    if (!confirmation) return;
    setNotice("");
    setChanging(true);
    try {
      let recovery = "";
      try {
        if (confirmation === "toggle") await spaceApi.toggle(space);
        else if (confirmation === "cleanup") await spaceApi.cleanup(space);
        else await spaceApi.remove(space);
      } catch (cause) {
        if (cause instanceof ApiError && cause.code === "KNOWLEDGE_CLEANUP")
          recovery = "知识库已撤权，远端待清理。请在服务恢复后重试清理。";
        else if (
          cause instanceof ApiError &&
          cause.status === 409 &&
          cause.code === "REVISION_CONFLICT"
        )
          recovery = "修订冲突，已刷新最新修订。请核对后再操作。";
        else recovery = "操作结果未确认，请核对最新目录。";
      }
      setConfirmation(undefined);
      // 服务状态可能在确认期间改变。撤权失败提示与恢复清理后均重新探测。
      if (confirmation === "cleanup" || recovery) health.reload();
      try {
        await reloadConfirmedState(catalog.reloadAsync);
        if (!recovery && confirmation !== "toggle") {
          setSelection("");
          if (spaces?.length === 1 && page > 0) setPage(page - 1);
        }
        setNotice(recovery);
      } catch {
        setNotice("目录刷新失败，请重新检查连接并核对状态，勿重复提交。");
      }
    } finally {
      setChanging(false);
    }
  }
  return (
    <div className="ov-workspace">
      <PageHeader
        title="知识库管理"
        actions={
          <>
            <Link className="ui-button" to="/knowledge-bases">
              旧版问答
            </Link>
            <Link className="ui-button" to="/skills">
              技能管理
            </Link>
            <span role="status" className="ov-status" data-ready={ready}>
              {health.loading ? (
                "正在连接…"
              ) : (
                <DiagnosticText
                  value={health.error || health.data?.message || "暂未连接"}
                />
              )}
            </span>
            <IconButton label="重新检查连接" onClick={refresh} variant="quiet">
              <RefreshCw size={16} aria-hidden="true" />
            </IconButton>
            {writable && (
              <Button
                variant="primary"
                disabled={!ready}
                icon={<Plus size={15} aria-hidden="true" />}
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
      {notice && <p role="alert">{notice}</p>}
      {catalog.error && (
        <p role="alert">
          <DiagnosticText value={catalog.error} />
        </p>
      )}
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
              icon={<BookOpen size={16} aria-hidden="true" />}
              onClick={() => setSelection(space.id)}
            >
              <span>
                {space.name}
                {space.cleanup_state
                  ? "（待清理）"
                  : !space.enabled && "（已停用）"}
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
                  {current.cleanup_state ? (
                    <Button
                      variant="quiet"
                      onClick={() => setConfirmation("cleanup")}
                    >
                      重试清理
                    </Button>
                  ) : (
                    <>
                      <Button
                        variant="quiet"
                        onClick={() => setConfirmation("toggle")}
                      >
                        {current.enabled ? "停用" : "启用"}
                      </Button>
                      <Button
                        variant="quiet"
                        icon={<Trash2 size={14} aria-hidden="true" />}
                        onClick={() => setConfirmation("delete")}
                      >
                        删除库
                      </Button>
                    </>
                  )}
                </div>
              )}
              <ConfirmationDialog
                open={Boolean(confirmation)}
                contextKey={`${current.id}:${current.revision}:${confirmation}`}
                tone={confirmation === "toggle" ? "primary" : "danger"}
                onClose={() => setConfirmation(undefined)}
                title={action.title}
                confirmLabel={action.label}
                description={
                  <span
                    className={
                      confirmation === "toggle" ? undefined : "ov-danger"
                    }
                  >
                    「{current.name}」修订 {current.revision}。{action.message}
                  </span>
                }
                onConfirm={() => confirm(current)}
              />
            </>
          )}
        </section>
        {current && !changing && ready && current.enabled && (
          <SpaceBrowser
            space={current}
            key={current.id + ":" + current.revision}
            writable={writable}
          />
        )}
        {current?.cleanup_state && (
          <p className="ov-hint">此库已撤权，远端文档待清理。</p>
        )}
        {current && !current.enabled && !current.cleanup_state && (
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
