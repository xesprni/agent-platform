/** 角色模板只填默认业务内容，底层选择真实已发布的 Agent 版本。 */
import { useState, useEffect } from "react";
import { Link } from "react-router-dom";
import {
  Button,
  Disclosure,
  ChoiceRow,
  ConfirmationDialog,
  Field,
  FormDialog,
  Input,
  JsonView,
  Select,
  Textarea,
  Toggle,
  Feedback,
} from "../../components/ui";
import { errorMessage } from "../../api/client";
import {
  BotApi,
  type Bot,
  type Team,
  type Draft,
  type Card,
  type Workspace,
} from "./api";
import type { Actions } from "./useTeam";
const roles = [
  [
    "总控助手",
    "统",
    "拆分需求并汇总团队成果",
    "先明确目标和完成标准，再向授权伙伴分派任务。遇到关键决策先征求确认。",
  ],
  [
    "财务报表助手",
    "财",
    "核对报表与收支明细",
    "先核实统计口径、期间和单位。标明差异及其依据，不代替用户批准付款。",
  ],
  [
    "合规审查助手",
    "审",
    "检查风险和审批条件",
    "逐条列出依据、缺失材料和建议。关键操作前请求人工确认。",
  ],
  [
    "客服助手",
    "客",
    "分类咨询并起草答复",
    "用简明语言回答，隐去个人信息。涉及退款或承诺先询问。",
  ],
  [
    "研发助手",
    "研",
    "排查问题并整理修复步骤",
    "给出复现步骤、影响范围和验证建议。上线前先确认。",
  ],
  ["自定义", "", "", ""],
];
function template(team: Team, index: number): Draft {
  const [name, avatar, description, soul_prompt] = roles[index];
  const first = team.agents[0];
  return {
    name: avatar ? name : "",
    avatar: avatar || "助",
    description,
    soul_prompt,
    color: index === 1 ? "success" : index === 2 ? "info" : "primary",
    agent_uid: first?.uid ?? "",
    agent_revision: first?.revision ?? 1,
    enabled: true,
    external: false,
    applications: [],
    partners: [],
    revision: 0,
  };
}
type FormProps = { team: Team; draft: Draft; set: (next: Draft) => void };
function ProfileFields({ team, draft, set }: FormProps) {
  const pick = (patch: Partial<Draft>) => set({ ...draft, ...patch });
  return (
    <div className="bot-stack">
      <Field label="名称">
        <Input
          value={draft.name}
          onChange={(e) => pick({ name: e.target.value })}
        />
      </Field>
      <div className="bot-row">
        <Field label="头像文字">
          <Input
            maxLength={6}
            value={draft.avatar}
            onChange={(e) => pick({ avatar: e.target.value })}
          />
        </Field>
        <Field label="标识颜色">
          <Select
            value={draft.color}
            onChange={(e) => {
              const color = e.target.value;
              if (
                color === "primary" ||
                color === "success" ||
                color === "info" ||
                color === "warning"
              )
                pick({ color });
            }}
          >
            <option value="primary">主题色</option>
            <option value="success">绿色</option>
            <option value="info">蓝色</option>
            <option value="warning">金色</option>
          </Select>
        </Field>
      </div>
      <Field label="职责">
        <Textarea
          rows={2}
          value={draft.description}
          onChange={(e) => pick({ description: e.target.value })}
        />
      </Field>
      <Field label="行为规范">
        <Textarea
          rows={3}
          value={draft.soul_prompt}
          onChange={(e) => pick({ soul_prompt: e.target.value })}
        />
      </Field>
      <Field label="已发布的 Agent 版本">
        <Select
          value={draft.agent_uid + "/" + draft.agent_revision}
          onChange={(e) => {
            const entry = team.agents.find(
              (a) => a.uid + "/" + a.revision === e.target.value,
            );
            if (entry)
              pick({ agent_uid: entry.uid, agent_revision: entry.revision });
          }}
          options={team.agents.map((a) => ({
            label: a.name + " · v" + a.revision,
            value: a.uid + "/" + a.revision,
          }))}
        />
      </Field>
      {team.agents_truncated && <small>仅显示最新 100 个已发布版本</small>}
      {!team.agents.length && (
        <Link to="/agents/manage">先创建并发布 Agent</Link>
      )}
    </div>
  );
}
function valid(draft: Draft) {
  return Boolean(
    draft.agent_uid &&
      draft.avatar.trim() &&
      draft.name.trim() &&
      draft.description.trim() &&
      draft.soul_prompt.trim(),
  );
}
type Common = { team: Team; actions: Actions };
export function Create({
  team,
  actions,
  close,
}: Common & { close: () => void }) {
  const [draft, set] = useState(() => template(team, 0));
  const [index, choose] = useState(0);
  return (
    <FormDialog
      open
      title="新建助手"
      dirty={
        index !== 0 ||
        JSON.stringify(draft) !== JSON.stringify(template(team, 0))
      }
      onClose={close}
      pending={actions.pending}
      footer={
        <Button
          variant="primary"
          loading={actions.pending}
          disabled={!valid(draft)}
          onClick={() =>
            void actions.run(async () => {
              const saved = await BotApi.save(draft);
              close();
              actions.select(saved.uid);
            })
          }
        >
          创建助手
        </Button>
      }
    >
      <Field label="角色模板">
        <Select
          value={index}
          onChange={(e) => {
            const i = Number(e.target.value);
            choose(i);
            set(template(team, i));
          }}
          options={roles.map(([label], i) => ({ value: i, label }))}
        />
      </Field>
      <ProfileFields team={team} draft={draft} set={set} />
    </FormDialog>
  );
}

function accessList(
  rows: Team["applications"],
  selected: string[],
  update: (ids: string[]) => void,
) {
  return rows.map((row) => (
    <ChoiceRow
      key={row.uid}
      label={row.name}
      checked={selected.includes(row.uid)}
      onChange={(event) =>
        update(
          event.target.checked
            ? [...selected, row.uid]
            : selected.filter((x) => x !== row.uid),
        )
      }
    />
  ));
}
function AgentCard({ bot }: { bot: Bot }) {
  const [card, set] = useState<Card>();
  const [error, failed] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    BotApi.card(bot.uid, controller.signal)
      .then(set)
      .catch((reason) => {
        if (!controller.signal.aborted) failed(errorMessage(reason));
      });
    return () => controller.abort();
  }, [bot.uid, bot.revision]);
  return (
    <section>
      <h3>Agent Card</h3>
      <small>
        {bot.enabled && bot.external ? "已对授权应用开放" : "仅预览，未开放"}
      </small>
      <Feedback error={error} />
      {card && <JsonView value={card} />}
    </section>
  );
}
function Remote({
  bot,
  workspace,
  actions,
}: {
  bot: Bot;
  workspace: Workspace;
  actions: Actions;
}) {
  const [url, setUrl] = useState(""),
    [token, setToken] = useState("");
  return (
    <Disclosure title="远端助手">
      <div className="bot-stack">
        {workspace.remotes_truncated && <small>仅显示最新 100 个远端</small>}
        {workspace.remotes.map((r) => (
          <div key={r.uid}>
            {r.name}{" "}
            <Button
              disabled={actions.pending}
              onClick={() =>
                void actions.run(() => BotApi.disable(bot.uid, r.uid))
              }
            >
              停用
            </Button>
          </div>
        ))}
        <Field label="公网 HTTPS 卡片地址">
          <Input value={url} onChange={(e) => setUrl(e.target.value)} />
        </Field>
        <Field label="远端 Bearer 凭据">
          <Input
            type="password"
            autoComplete="off"
            value={token}
            onChange={(e) => setToken(e.target.value)}
          />
        </Field>
        <Button
          loading={actions.pending}
          disabled={!url || !token}
          onClick={() =>
            void actions.run(async () => {
              await BotApi.register(bot.uid, { url, token });
              setToken("");
              setUrl("");
            })
          }
        >
          验证并登记
        </Button>
      </div>
    </Disclosure>
  );
}
export function Settings({
  active,
  team,
  bot,
  workspace,
  actions,
}: Common & { active: boolean; bot: Bot; workspace: Workspace }) {
  const [draft, set] = useState<Draft>(() => {
    const {
      name,
      description,
      soul_prompt,
      avatar,
      color,
      enabled,
      partners,
      external,
      applications,
      revision,
      agent_uid,
      agent_revision,
    } = bot;
    return {
      name,
      description,
      soul_prompt,
      avatar,
      color,
      enabled,
      partners,
      external,
      applications,
      revision,
      agent_uid,
      agent_revision,
    };
  });
  const [confirm, show] = useState(false);
  // 同一助手和修订的设置草稿跨页签保留。隐藏时不请求卡片，也不保留远端凭据输入。
  if (!active) return null;
  const others = team.bots.filter((b) => b.uid !== bot.uid);
  const partners = draft.partners.filter((id) =>
    others.some((row) => row.uid === id),
  );
  const applications = draft.applications.filter((id) =>
    team.applications.some((row) => row.uid === id),
  );
  const missing =
    partners.length !== draft.partners.length ||
    (team.admin && applications.length !== draft.applications.length);
  return (
    <div className="bot-stack">
      <Toggle
        label="启用助手"
        checked={draft.enabled}
        onCheckedChange={(enabled) => set({ ...draft, enabled })}
      />
      <ProfileFields team={team} draft={draft} set={set} />
      {missing && (
        <div>
          <p>部分伙伴或应用已失效或不在当前列表。请核对后决定是否移除。</p>
          <Button
            disabled={actions.pending}
            onClick={() =>
              set({
                ...draft,
                partners,
                applications: team.admin ? applications : draft.applications,
              })
            }
          >
            移除未列出的授权
          </Button>
        </div>
      )}
      <h3>允许协作的伙伴</h3>
      {others.length ? (
        accessList(others, draft.partners, (partners) =>
          set({ ...draft, partners }),
        )
      ) : (
        <small>再创建一位助手即可协作</small>
      )}
      {team.admin && (
        <>
          <Toggle
            label="对外开放 A2A"
            checked={draft.external}
            onCheckedChange={(external) =>
              set({
                ...draft,
                external,
                applications: external ? draft.applications : [],
              })
            }
          />
          {draft.external && (
            <>
              <small>仅开放给选中的应用。请使用租户共享的 Agent。</small>
              {team.applications_truncated && (
                <small>仅显示最新 100 个应用</small>
              )}
              {team.applications.length ? (
                accessList(
                  team.applications,
                  draft.applications,
                  (applications) => set({ ...draft, applications }),
                )
              ) : (
                <Link to="/system/applications">先登记调用应用</Link>
              )}
            </>
          )}
        </>
      )}
      <Button
        variant="primary"
        loading={actions.pending}
        disabled={
          !valid(draft) ||
          (bot.restricted && draft.agent_uid === bot.agent_uid) ||
          (draft.external && !draft.applications.length)
        }
        onClick={() => void actions.run(() => BotApi.save(draft, bot.uid))}
      >
        保存设置
      </Button>
      <AgentCard bot={bot} />
      {team.admin && (
        <Remote bot={bot} workspace={workspace} actions={actions} />
      )}
      <Button
        variant="quiet"
        disabled={actions.pending}
        onClick={() => show(true)}
      >
        归档助手
      </Button>
      <ConfirmationDialog
        open={confirm}
        contextKey={bot.uid + bot.revision}
        title={"归档" + bot.name + "？"}
        description="将取消该助手的在途任务、待确认运行和下游委派，保留历史运行记录。"
        confirmLabel="归档"
        onClose={() => show(false)}
        onConfirm={async () => {
          await BotApi.archive(bot);
          actions.select("");
        }}
      />
    </div>
  );
}
