/** 角色团队工作台。个人主页、任务对话与辅助面板共享同一选择。 */
import { useState } from "react";
import { Plus, RefreshCw } from "lucide-react";
import {
  Button,
  IconButton,
  Loading,
  PageHeader,
  Tabs,
  WorkspaceFrame,
} from "../../components/ui";
import { Chat } from "./Chat";
import { NewChat, Task, Memories } from "./Items";
import { Create, Settings } from "./Profiles";
import { useTeam } from "./useTeam";
import "./bots.css";

type Tab = "items" | "memory" | "settings";
export default function BotsPage() {
  const actions = useTeam();
  const { data, bot } = actions;
  const [tab, choose] = useState<Tab>("items");
  const [dialog, open] = useState<"create" | "task">();
  const close = () => open(undefined);
  const space = data?.workspace;
  return (
    <WorkspaceFrame
      scroll="delegated"
      label="助手团队"
      header={
        <PageHeader
          title="助手团队"
          actions={
            <>
              <IconButton
                disabled={actions.pending}
                label="刷新团队"
                onClick={actions.retry}
              >
                <RefreshCw aria-hidden="true" size={15} />
              </IconButton>
              <Button
                variant="primary"
                icon={<Plus aria-hidden="true" size={15} />}
                disabled={!data || actions.pending}
                onClick={() => open("create")}
              >
                新建助手
              </Button>
            </>
          }
        />
      }
    >
      <Loading
        loading={actions.loading && !data}
        error={actions.error}
        retry={actions.retry}
      />
      {data && dialog === "create" && (
        <Create actions={actions} team={data.team} close={close} />
      )}
      {bot && dialog === "task" && (
        <NewChat actions={actions} bot={bot} close={close} />
      )}
      {data && !bot && (
        <div className="bot-welcome">
          <h2>从一位助手开始</h2>
          <p>选择角色模板，绑定已发布的 Agent，就能开始对话。</p>
          <Button disabled={actions.pending} onClick={() => open("create")}>
            选择模板
          </Button>
        </div>
      )}
      {bot && data && data.history && space && (
        <div className="bot-grid" aria-busy={actions.loading}>
          <nav className="bot-list" aria-label="我的助手">
            {data.team.bots_truncated && <small>仅显示最新 100 位助手</small>}
            {data.team.bots.map((row) => (
              <Button
                variant="quiet"
                key={row.uid}
                disabled={actions.pending && !actions.loading}
                aria-pressed={bot.uid === row.uid}
                onClick={() => {
                  choose("items");
                  actions.select(row.uid);
                }}
              >
                <span
                  aria-hidden="true"
                  className="bot-face"
                  data-color={row.color}
                >
                  {row.avatar}
                </span>
                <span>
                  <strong>{row.name}</strong>
                  <small>
                    {row.restricted
                      ? "请改绑 Agent"
                      : row.enabled
                        ? "已启用"
                        : "已停用"}
                    {row.needs > 0 && <b> · {row.needs} 待我确认</b>}
                  </small>
                </span>
              </Button>
            ))}
          </nav>
          <Chat
            actions={actions}
            team={data.team}
            bot={bot}
            chat={data.chat}
            history={data.history}
            workspace={space}
            create={() => open("task")}
          />
          <aside className="bot-side" aria-label="助手详情">
            <Tabs<Tab>
              label="助手详情"
              value={tab}
              onChange={choose}
              items={[
                { label: "任务项", value: "items" },
                { label: "记忆", value: "memory" },
                { label: "设置与 A2A", value: "settings" },
              ]}
            />
            <div
              className="bot-stack"
              role="tabpanel"
              aria-label={
                tab === "items"
                  ? "任务项"
                  : tab === "memory"
                    ? "记忆"
                    : "设置与 A2A"
              }
              key={bot.uid}
            >
              {bot.restricted && (
                <small>
                  绑定的 Agent 已不可用，请改绑或归档。仍可取消自己的运行。
                </small>
              )}
              {tab === "items" && space.items_truncated && (
                <small>仅显示前 100 个任务，待确认优先</small>
              )}
              {tab === "memory" && space.memories_truncated && (
                <small>仅显示最近 100 条记忆</small>
              )}
              {tab === "items" && (
                <>
                  <Button
                    disabled={actions.pending || bot.restricted}
                    onClick={() => open("task")}
                  >
                    新建任务
                  </Button>
                  {!space.items.length && (
                    <small>
                      暂无任务。新建任务并写下完成标准，随时查看进展。
                    </small>
                  )}
                  {space.items.map((item) => (
                    <Task
                      key={item.uid + item.revision}
                      bot={bot}
                      actions={actions}
                      item={item}
                    />
                  ))}
                </>
              )}
              {tab === "memory" && (
                <Memories actions={actions} bot={bot} rows={space.memories} />
              )}
              {tab === "settings" && (
                <Settings
                  key={bot.uid + bot.revision}
                  team={data.team}
                  actions={actions}
                  bot={bot}
                  workspace={space}
                />
              )}
            </div>
          </aside>
        </div>
      )}
    </WorkspaceFrame>
  );
}
