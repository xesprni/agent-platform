/** 显式绑定选择，不因翻页、停用或暂时不可见而静默删除已有引用。 */
import { useCallback, useState } from "react";
import { Button, ChoiceRow, Loading } from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { spaceApi, SpaceLimits } from "../knowledge";
import type { AgentConfigFieldsProps } from "./types";

export function KnowledgeBindings({
  config,
  onChange,
  disabled,
}: AgentConfigFieldsProps & { disabled: boolean }) {
  const [page, setPage] = useState(0);
  const spaces = useRequest(
    useCallback((signal: AbortSignal) => spaceApi.spaces(page, signal), [page]),
  );
  const ids = config.tools.knowledge_base_ids ?? [];
  function change(id: string, checked: boolean) {
    const next = checked ? [...ids, id] : ids.filter((item) => item !== id);
    onChange({
      ...config,
      tools: { ...config.tools, knowledge_base_ids: next },
    });
  }
  return (
    <>
      <p>
        最多绑定 {SpaceLimits.bindings} 个知识库，已选 {ids.length}{" "}
        个。选中后开放目录、检索和分层阅读。发布固定库范围，文档内容随索引更新。
      </p>
      {disabled && <p>当前配置只读，无法更改绑定。</p>}
      {ids.length >= SpaceLimits.bindings && (
        <p role="status">已达绑定上限，请先取消其他绑定。</p>
      )}
      {spaces.data?.items.some((item) => !item.enabled) && (
        <p>停用库不能新增绑定，已绑定项可取消。</p>
      )}
      {spaces.loading && <Loading loading />}
      {spaces.error && <p role="alert">{spaces.error}</p>}
      {spaces.data?.items.map((space) => (
        <ChoiceRow
          key={space.id}
          label={space.name + (space.enabled ? "" : "（已停用）")}
          checked={ids.includes(space.id)}
          disabled={
            disabled ||
            (!ids.includes(space.id) &&
              (!space.enabled || ids.length >= SpaceLimits.bindings))
          }
          onChange={(event) => change(space.id, event.target.checked)}
        />
      ))}
      {spaces.data?.total === 0 && <p>请先在知识库管理中新建知识库。</p>}
      {!spaces.loading &&
        !spaces.error &&
        ids
          .filter((id) => !spaces.data?.items.some((item) => item.id === id))
          .map((id) => (
            <ChoiceRow
              key={id}
              label={`已绑定，当前页不可见 · ${id}`}
              checked
              disabled={disabled}
              onChange={() => change(id, false)}
            />
          ))}
      <div className="actions">
        {page > 0 && <Button onClick={() => setPage(page - 1)}>上一页</Button>}
        {(page + 1) * SpaceLimits.page < (spaces.data?.total ?? 0) && (
          <Button onClick={() => setPage(page + 1)}>下一页</Button>
        )}
      </div>
    </>
  );
}
