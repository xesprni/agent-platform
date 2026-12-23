/** 模型目录与请求预算，目录只展示管理员登记能力，不声称已实测供应商。 */
import { usePagination } from "../../hooks/usePagination";
import { useCallback } from "react";
import { z } from "zod";
import { api, ApiDefaults } from "../../api/client";
import { listSchema } from "../../api/contracts";
import {
  Field,
  Loading,
  Pagination,
  Toggle,
  Disclosure,
  Input,
  Select,
  Button,
} from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { modelOutputTokensSchema, type AgentConfig } from "./types";
import { agentBudgetLimits } from "../../api/generated/agentBudgetLimits";
const outputTokenLimits = agentBudgetLimits.modelMaxTokens;
const connection = z.object({
  id: z.string(),
  name: z.string(),
  enabled: z.boolean(),
});
const model = z.object({
  model_id: z.string(),
  capabilities: z.object({
    streaming: z.boolean(),
    structured_output: z.boolean(),
    temperature: z.boolean(),
    top_p: z.boolean(),
    context_window: z.number().int().positive().nullable().optional(),
  }),
  capability_source: z.string(),
});
const catalogSchema = listSchema(model).extend({
  revision: z.number(),
  provider: z.string(),
  base_url: z.string(),
});
export function AgentModelFields({
  config,
  fixedModelRevision,
  onChange,
}: {
  config: AgentConfig;
  fixedModelRevision?: number;
  onChange: (config: AgentConfig) => void;
}) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const {
    page: modelPage,
    setPage: setModelPage,
    pageSize: modelPageSize,
    setPageSize: setModelPageSize,
  } = usePagination();
  const connections = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/model-connections?offset=${page * pageSize}&limit=${pageSize}&include_cli=true`,
          listSchema(connection),
          { signal },
        ),
      [page, pageSize],
    ),
  );
  const catalog = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        config.model.connection_id
          ? api.request(
              `/model-connections/${config.model.connection_id}/catalog?offset=${modelPage * modelPageSize}&limit=${modelPageSize}`,
              catalogSchema,
              { signal },
            )
          : Promise.resolve(null),
      [config.model.connection_id, modelPage, modelPageSize],
    ),
  );
  const current = catalog.data?.items.find(
    (item) => item.model_id === config.model.model_id,
  );
  const update = (next: Partial<AgentConfig["model"]>) =>
    onChange({ ...config, model: { ...config.model, ...next } });
  return (
    <div className="form-stack">
      <div className="form-grid">
        <Field label="模型连接">
          <Select
            value={config.model.connection_id}
            onChange={(event) => {
              update({ connection_id: event.target.value });
              setModelPage(0);
            }}
          >
            <option value="">请选择连接</option>
            {config.model.connection_id &&
              !connections.data?.items.some(
                (item) => item.id === config.model.connection_id,
              ) && (
                <option value={config.model.connection_id}>
                  {config.model.connection_id}（当前选择）
                </option>
              )}
            {connections.data?.items.map((item) => (
              <option key={item.id} value={item.id} disabled={!item.enabled}>
                {item.name}
                {!item.enabled ? "（停用）" : ""}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="模型">
          <Select
            value={config.model.model_id}
            onChange={(event) => update({ model_id: event.target.value })}
          >
            <option value="">请选择模型</option>
            {config.model.model_id && !current && (
              <option value={config.model.model_id}>
                {config.model.model_id}（未在本页目录）
              </option>
            )}
            {catalog.data?.items.map((item) => (
              <option key={item.model_id}>{item.model_id}</option>
            ))}
          </Select>
        </Field>
      </div>
      <Loading {...connections} />
      <Loading {...catalog} />
      {connections.data &&
        (connections.data.total > pageSize ||
          page > 0 ||
          pageSize !== ApiDefaults.pageSize) && (
          <Pagination
            pageSize={pageSize}
            onPageSizeChange={setPageSize}
            page={page}
            total={connections.data.total}
            onChange={setPage}
          />
        )}
      {catalog.data &&
        (catalog.data.total > modelPageSize ||
          modelPage > 0 ||
          modelPageSize !== ApiDefaults.pageSize) && (
          <Pagination
            pageSize={modelPageSize}
            onPageSizeChange={setModelPageSize}
            page={modelPage}
            total={catalog.data.total}
            onChange={setModelPage}
          />
        )}
      {catalog.data && (
        <p className="muted">
          {catalog.data.provider} · {catalog.data.base_url} ·{" "}
          {fixedModelRevision && `当前已固定修订 r${fixedModelRevision} · `}
          连接最新修订 r{catalog.data.revision}，发布时固定依赖修订。
        </p>
      )}
      {catalog.data?.provider === "cli" &&
        config.model.retry.max_retries > 0 && (
          <p role="alert">
            CLI 不支持自动重试，请将最大重试次数改为 0 后再发布。
          </p>
        )}
      {catalog.data?.provider === "cli" && (
        <p className="muted">
          CLI
          只支持纯文本。请关闭流式输出、重试及全部工具和技能，采样参数留空，工作区选择只读。
        </p>
      )}
      {current && (
        <p className="muted">
          结构化输出：
          {current.capabilities.structured_output ? "已登记支持" : "未登记支持"}
          ；上下文窗口：
          {current.capabilities.context_window?.toLocaleString() ?? "未知"}
          {current.capabilities.context_window ? " token" : ""}；能力来自
          {current.capability_source === "model" ? "模型覆盖" : "连接默认"}。
        </p>
      )}
      <div className="form-grid">
        <Field
          label="最大输出 token"
          help="限制一次模型回复的长度。请按模型的输出能力填写，并在上下文窗口和运行总预算中为输入留出空间。"
          error={
            modelOutputTokensSchema.safeParse(config.model.max_tokens).success
              ? undefined
              : `请输入 ${outputTokenLimits.minimum} 至 ${outputTokenLimits.maximum.toLocaleString()} 之间的整数。`
          }
          hint={
            config.execution.max_tokens < config.model.max_tokens
              ? "当前运行总预算低于最大输出预留，请在“执行与权限”调整；保存配置不会自动增加已有预算。"
              : undefined
          }
        >
          <Input
            type="number"
            min={outputTokenLimits.minimum}
            max={outputTokenLimits.maximum}
            value={config.model.max_tokens}
            onChange={(event) =>
              update({ max_tokens: Number(event.target.value) })
            }
          />
        </Field>
        <Field
          label="采样温度"
          help="值越高输出越多样；留空使用所选模型默认值。"
          hint={
            current && !current.capabilities.temperature
              ? "当前连接未声明此能力；保持留空，或先核实并更新模型连接能力。"
              : undefined
          }
        >
          <Input
            type="number"
            min={0}
            max={2}
            step={0.1}
            value={config.model.temperature ?? ""}
            onChange={(event) =>
              update({
                temperature: event.target.value
                  ? Number(event.target.value)
                  : null,
              })
            }
          />
        </Field>
        <Field
          label="采样范围"
          help="控制候选词概率范围；留空使用所选模型默认值，通常无需与采样温度同时调整。"
          hint={
            current && !current.capabilities.top_p
              ? "当前连接未声明此能力；保持留空，或先核实并更新模型连接能力。"
              : undefined
          }
        >
          <Input
            type="number"
            min={0.01}
            max={1}
            step={0.01}
            value={config.model.top_p ?? ""}
            onChange={(event) =>
              update({
                top_p: event.target.value ? Number(event.target.value) : null,
              })
            }
          />
        </Field>
        <Toggle
          checked={config.model.streaming}
          label="流式输出"
          onCheckedChange={(checked) => update({ streaming: checked })}
          description={
            current && !current.capabilities.streaming
              ? "当前连接未声明支持流式输出。"
              : "逐步显示模型回复"
          }
          error={
            current && !current.capabilities.streaming && config.model.streaming
              ? "请关闭流式输出，或先核实并更新模型连接能力。"
              : undefined
          }
        />
      </div>
      <Disclosure title="请求时限与重试">
        <div className="form-grid">
          <div>
            <p>模型单次请求时限</p>
            {config.model.request_timeout_seconds === null ? (
              <p className="muted">
                不设单次时限，仍受整轮运行预算和主动取消控制。
              </p>
            ) : (
              <>
                <p className="muted">
                  当前修订保留每次 {config.model.request_timeout_seconds}{" "}
                  秒的时限。
                </p>
                <Button
                  onClick={() => update({ request_timeout_seconds: null })}
                >
                  取消单次时限
                </Button>
              </>
            )}
          </div>
          <Field
            label="最大重试次数（不含首次）"
            help="新建默认2次。仅暂时故障且尚未释放流输出时重试，每次计入运行预算。"
          >
            <Input
              type="number"
              min={0}
              max={2}
              value={config.model.retry.max_retries}
              onChange={(event) =>
                update({
                  retry: {
                    backoff_seconds: config.model.retry.backoff_seconds,
                    max_retries: Number(event.target.value),
                  },
                })
              }
            />
          </Field>
          <Field label="重试等待（秒）">
            <Input
              type="number"
              min={0}
              max={5}
              step={0.1}
              value={config.model.retry.backoff_seconds}
              onChange={(event) =>
                update({
                  retry: {
                    max_retries: config.model.retry.max_retries,
                    backoff_seconds: Number(event.target.value),
                  },
                })
              }
            />
          </Field>
        </div>
        <p className="muted">
          每次请求独立消耗调用与 token
          预算；首个流片段后不自动重试。总活动时长仍由执行页限制。
        </p>
      </Disclosure>
    </div>
  );
}
