/** 所有来源映射归属同一策略草稿；切换仅选择编辑对象，不改变触发器。 */
import { useCallback, useState } from "react";
import type { PolicyBundle } from "../../../api/contracts";
import {
  Button,
  Feedback,
  Field,
  Loading,
  Pagination,
  Select,
} from "../../../components/ui";
import { usePagination } from "../../../hooks/usePagination";
import { useRequest } from "../../../hooks/useRequest";
import { usePolicyDraftInputs } from "../PolicyDraftInputs";
import { kafkaInputApi } from "./api";
import { KafkaInputEditorDefaults } from "./constants";
import { MappingEditor } from "./MappingEditor";
import { createMapping, removeMapping, updateMapping } from "./mapping";
import "./kafka-inputs.css";

interface KafkaInputsEditorProps {
  changeId: string;
  bundle: PolicyBundle;
  disabled: boolean;
  active: boolean;
  onChange: (bundle: PolicyBundle) => void;
}
export function KafkaInputsEditor({
  changeId,
  bundle,
  disabled,
  active,
  onChange,
}: KafkaInputsEditorProps) {
  const entries = bundle.kafka_inputs?.entries ?? [];
  const [selectedId, setSelectedId] = useState(entries[0]?.trigger_id ?? "");
  const [newId, setNewId] = useState("");
  const [error, setError] = useState("");
  const { protect } = usePolicyDraftInputs();
  const { page, pageSize, setPage, setPageSize } = usePagination();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        kafkaInputApi.list({
          changeId,
          limit: pageSize,
          offset: page * pageSize,
          signal,
        }),
      [changeId, pageSize, page],
    ),
  );
  const source = query.data?.items.find((item) => item.trigger_id === newId);
  const newSource = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        source
          ? kafkaInputApi.source({
              changeId,
              triggerId: source.trigger_id,
              revision: source.revision,
              signal,
            })
          : Promise.resolve(null),
      [changeId, source],
    ),
  );
  const selected =
    entries.find((entry) => entry.trigger_id === selectedId) ?? entries[0];
  const current = query.data?.items.find(
    (item) => item.trigger_id === selected?.trigger_id,
  );
  return (
    <div className="kafka-inputs-editor">
      <p>
        先在触发器声明消息结构，再将消息字段映射到策略输入。配置保存并审核发布后生效。
      </p>
      <div className="toolbar">
        <Button onClick={query.reload} disabled={query.loading}>
          刷新来源
        </Button>
        <span className="muted">
          修改触发器后刷新，已有映射仍保留固定修订。
        </span>
      </div>
      <Loading
        loading={query.loading}
        error={query.error}
        retry={query.reload}
      />
      <div className="kafka-inputs-choices">
        <Field label="已配置消息来源">
          <Select
            value={selected?.trigger_id ?? ""}
            disabled={!entries.length}
            onChange={(event) =>
              protect(() => setSelectedId(event.target.value))
            }
          >
            {!entries.length && <option value="">尚未配置映射</option>}
            {entries.map((entry) => (
              <option key={entry.trigger_id} value={entry.trigger_id}>
                {query.data?.items.find(
                  (item) => item.trigger_id === entry.trigger_id,
                )?.name ?? entry.trigger_id}{" "}
                · r{entry.source_revision}
              </option>
            ))}
          </Select>
        </Field>
        {!disabled && (
          <Field label="添加触发器来源">
            <Select
              searchable
              value={newId}
              onChange={(event) => setNewId(event.target.value)}
            >
              <option value="">选择本策略的触发器</option>
              {query.data?.items.map((item) => (
                <option
                  key={item.trigger_id}
                  value={item.trigger_id}
                  disabled={
                    !item.has_schema ||
                    entries.some(
                      (entry) => entry.trigger_id === item.trigger_id,
                    )
                  }
                >
                  {item.name} · {item.topic}
                  {!item.has_schema
                    ? " · 未定义 Schema"
                    : item.enabled
                      ? ""
                      : " · 已停用"}
                </option>
              ))}
            </Select>
          </Field>
        )}
      </div>
      {!disabled && (
        <div className="toolbar">
          <Button
            disabled={
              !newSource.data?.message_schema ||
              newSource.loading ||
              entries.length >= KafkaInputEditorDefaults.maxMappings
            }
            onClick={() => {
              if (!newSource.data) return;
              try {
                const mapping = createMapping(newSource.data);
                protect(() => {
                  onChange(updateMapping(bundle, mapping));
                  setSelectedId(mapping.trigger_id);
                  setNewId("");
                  setError("");
                });
              } catch (cause) {
                setError(
                  cause instanceof Error ? cause.message : "来源不可用。",
                );
              }
            }}
          >
            添加映射
          </Button>
          <span className="muted">
            没有来源时，先创建绑定此策略的停用触发器并声明 Schema。
          </span>
        </div>
      )}
      {newId && (
        <Loading
          loading={newSource.loading}
          error={newSource.error}
          retry={newSource.reload}
        />
      )}
      {query.data && (page > 0 || query.data.total > pageSize) && (
        <Pagination
          page={page}
          pageSize={pageSize}
          total={query.data.total}
          onChange={setPage}
          onPageSizeChange={setPageSize}
        />
      )}
      <Feedback placement="inline" error={error} />
      {selected ? (
        <MappingEditor
          key={selected.trigger_id}
          changeId={changeId}
          mapping={selected}
          latestRevision={current?.revision}
          latestDigest={current?.schema_digest}
          bundle={bundle}
          disabled={disabled}
          active={active}
          onChange={(mapping) => onChange(updateMapping(bundle, mapping))}
          onRemove={() =>
            protect(() => onChange(removeMapping(bundle, selected.trigger_id)))
          }
          onSchema={(inputSchema) =>
            onChange({ ...bundle, input_schema: inputSchema })
          }
        />
      ) : (
        <p className="muted">
          没有映射的触发器继续按标准评估请求格式处理消息。
        </p>
      )}
    </div>
  );
}
