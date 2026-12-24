/** 任务卡只提交当前修订。确认自由回答与普通进展备注分开。 */
import { useState } from "react";
import {
  Button,
  ConfirmationDialog,
  Disclosure,
  Field,
  FormDialog,
  Input,
  Textarea,
  Toggle,
} from "../../components/ui";
import { BotApi, type Item, type Bot, type Note, type Memory } from "./api";
import type { Actions } from "./useTeam";

type Context = { bot: Bot; actions: Actions };
const states: Record<Item["state"], string> = {
  planned: "待开始",
  in_progress: "进行中",
  waiting: "等待中",
  needs_you: "待我确认",
  done: "已完成",
  canceled: "已取消",
};

export function NewChat({
  bot,
  actions,
  close,
}: Context & { close: () => void }) {
  const [title, setTitle] = useState(""),
    [standard, setStandard] = useState("");
  return (
    <FormDialog
      open
      title="新建任务对话"
      dirty={Boolean(title || standard)}
      pending={actions.pending}
      onClose={close}
      footer={
        <Button
          variant="primary"
          loading={actions.pending}
          disabled={!title.trim()}
          onClick={() =>
            void actions.run(async () => {
              const saved = await BotApi.chat(bot.uid, {
                title,
                done_means: standard.trim() || null,
              });
              close();
              actions.select(bot.uid, saved.uid);
            })
          }
        >
          创建对话
        </Button>
      }
    >
      <Field label="任务名称">
        <Input
          maxLength={120}
          value={title}
          onChange={(e) => setTitle(e.target.value)}
        />
      </Field>
      <Field label="完成标准" hint="填写后同步创建任务卡，留空只建对话。">
        <Textarea
          value={standard}
          onChange={(e) => setStandard(e.target.value)}
        />
      </Field>
    </FormDialog>
  );
}

export function Task({ item, bot, actions }: Context & { item: Item }) {
  const [note, setNote] = useState("");
  const [cancel, ask] = useState(false);
  const change = (state: Item["state"], text = "") =>
    void actions.run(() => BotApi.change(bot.uid, item, { state, note: text }));
  const active = item.state === "in_progress",
    needs = item.state === "needs_you",
    finished = item.state === "done" || item.state === "canceled";
  return (
    <article className="bot-record" data-needs={needs}>
      <div className="bot-between">
        <strong>{item.title}</strong>
        <small>{states[item.state]}</small>
      </div>
      <p>{item.done_means}</p>
      {needs && (
        <>
          <small>{item.context}</small>
          <h3>{item.question}</h3>
          <div className="bot-row">
            {item.choices.map((choice, i) => (
              <Button
                key={i}
                disabled={actions.pending || bot.restricted}
                onClick={() => change("in_progress", choice)}
              >
                {choice}
              </Button>
            ))}
          </div>
        </>
      )}
      {(active || needs || item.state === "waiting") && (
        <div className="bot-row">
          <Input
            aria-label={needs ? "回复确认问题" : "记录进展"}
            placeholder={needs ? "也可以直接回复" : "记录进展"}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
          <Button
            variant="primary"
            disabled={!note.trim() || actions.pending || bot.restricted}
            onClick={() => change(needs ? "in_progress" : item.state, note)}
          >
            {needs ? "回复" : "记录"}
          </Button>
        </div>
      )}
      <div className="bot-row">
        <Button
          variant="quiet"
          disabled={actions.pending && !actions.loading}
          onClick={() => actions.select(bot.uid, item.chat_uid)}
        >
          打开对话
        </Button>
        {!finished && !needs && (
          <Button
            disabled={actions.pending}
            onClick={() => change(active ? "waiting" : "in_progress")}
          >
            {active ? "等待" : item.state === "planned" ? "开始" : "继续"}
          </Button>
        )}
        {active && (
          <Button disabled={actions.pending} onClick={() => change("done")}>
            完成
          </Button>
        )}
        {!finished && (
          <Button
            variant="quiet"
            disabled={actions.pending}
            onClick={() => ask(true)}
          >
            取消任务
          </Button>
        )}
      </div>
      <ConfirmationDialog
        open={cancel}
        title="取消任务？"
        description={item.title + " 的当前运行也将停止。"}
        confirmLabel="确认取消"
        contextKey={item.uid + item.revision}
        onClose={() => ask(false)}
        onConfirm={async () => {
          await BotApi.change(bot.uid, item, { state: "canceled" });
          actions.refresh();
        }}
      />
      <Disclosure title="进展记录">
        {item.events_truncated && <small>仅显示最近 20 条进展</small>}
        {item.events.map((note, i) => (
          <p key={i}>{statesFromNote(note)}</p>
        ))}
      </Disclosure>
    </article>
  );
}
function statesFromNote(note: string) {
  return Object.entries(states).find(([key]) => key === note)?.[1] ?? note;
}

const blank: Note = {
  topic: "工作偏好",
  content: "",
  source: "手动记录",
  active: true,
  revision: 0,
};
export function Memories({ bot, actions, rows }: Context & { rows: Memory[] }) {
  const [edit, setEdit] = useState<{
    draft: Note;
    id?: string;
    dirty?: boolean;
  }>();
  const [remove, setRemove] = useState<Memory>();
  function patch(value: Partial<Note>) {
    if (edit)
      setEdit({ ...edit, dirty: true, draft: { ...edit.draft, ...value } });
  }
  return (
    <>
      <Button
        disabled={actions.pending}
        onClick={() => setEdit({ draft: blank })}
      >
        新增记忆
      </Button>
      {!rows.length && (
        <small>记录长期有效的事实和偏好。请勿填写密钥或令牌。</small>
      )}
      {rows.map((m) => (
        <article key={m.uid} className="bot-record">
          <div className="bot-between">
            <strong>{m.topic}</strong>
            <small>{m.active ? "有效" : "已暂停"}</small>
          </div>
          <p>{m.content}</p>
          <small>
            {m.created_at.slice(0, 10)} · {m.source}
          </small>
          <div className="bot-row">
            <Button
              variant="quiet"
              disabled={actions.pending}
              onClick={() =>
                setEdit({
                  id: m.uid,
                  draft: {
                    topic: m.topic,
                    content: m.content,
                    source: m.source,
                    active: m.active,
                    revision: m.revision,
                  },
                })
              }
            >
              编辑
            </Button>
            <Button
              variant="quiet"
              disabled={actions.pending}
              onClick={() => setRemove(m)}
            >
              遗忘
            </Button>
          </div>
        </article>
      ))}
      {edit && (
        <FormDialog
          open
          dirty={edit.dirty}
          title={edit.id ? "编辑记忆" : "新增记忆"}
          onClose={() => setEdit(undefined)}
          pending={actions.pending}
          footer={
            <Button
              variant="primary"
              disabled={
                !edit.draft.content.trim() ||
                !edit.draft.topic.trim() ||
                !edit.draft.source.trim()
              }
              loading={actions.pending}
              onClick={() =>
                void actions.run(async () => {
                  await BotApi.memory(bot.uid, edit.draft, edit.id);
                  setEdit(undefined);
                })
              }
            >
              保存记忆
            </Button>
          }
        >
          <Field label="主题">
            <Input
              value={edit.draft.topic}
              onChange={(e) => patch({ topic: e.target.value })}
            />
          </Field>
          <Field label="事实内容" hint="不能包含密码、密钥或令牌。">
            <Textarea
              value={edit.draft.content}
              onChange={(e) => patch({ content: e.target.value })}
            />
          </Field>
          <Field label="来源">
            <Input
              value={edit.draft.source}
              onChange={(e) => patch({ source: e.target.value })}
            />
          </Field>
          <Toggle
            label="有效"
            checked={edit.draft.active}
            onCheckedChange={(active) => patch({ active })}
          />
        </FormDialog>
      )}
      {remove && (
        <ConfirmationDialog
          open
          title={"遗忘「" + remove.topic + "」？"}
          contextKey={remove.uid + remove.revision}
          description="新对话不再注入这条记忆，已接受的运行保留原快照。"
          confirmLabel="确认遗忘"
          onClose={() => setRemove(undefined)}
          onConfirm={async () => {
            await BotApi.forget(bot.uid, remove);
            setRemove(undefined);
            actions.refresh();
          }}
        />
      )}
    </>
  );
}
