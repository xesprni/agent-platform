/** 分页历史与轮换兼容范围共用权威修订列表，不靠任意文本猜测版本。 */
import { usePagination } from "../../hooks/usePagination";
import {
  ChoiceRow,
  Button,
  JsonDetails,
  Status,
  Loading,
  Pagination,
} from "../../components/ui";
import { FormDialog } from "../../components/overlay/FormDialog";
import { useCallback, useState } from "react";
import { z } from "zod";
import { api } from "../../api/client";
import { connectionSnapshotSchema, listSchema } from "../../api/contracts";

import { useRequest } from "../../hooks/useRequest";
import { ConnectionConfigurationSummary } from "./ConnectionConfigurationSummary";
import { ConnectionPresentation } from "./presentation";
const historySchema = connectionSnapshotSchema.extend({
  credential_verified: z.boolean().nullable().optional(),
  created_at: z.string().optional(),
});
export function ConnectionHistory({
  connectionId,
  current,
  selected,
  onChange,
  disabled,
  readOnly = false,
}: {
  connectionId: string;
  current: number;
  selected: number[];
  onChange: (revisions: number[]) => void;
  disabled: boolean;
  readOnly?: boolean;
}) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const [reading, setReading] = useState<z.infer<typeof historySchema>>();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/connections/${encodeURIComponent(connectionId)}/revisions?offset=${page * pageSize}&limit=${pageSize}`,
          listSchema(historySchema).refine(
            (value) => value.items.every((item) => item.id === connectionId),
            "连接历史响应与当前对象不一致",
          ),
          { signal },
        ),
      [connectionId, page, pageSize],
    ),
  );
  return (
    <section>
      <h4>{readOnly ? "历史修订" : "历史修订与待验证兼容范围"}</h4>
      {!readOnly && (
        <p className="muted">
          当前修订 r{current}{" "}
          必须验证。勾选历史修订后，轮换会逐一真实探测；未选修订不可使用新凭据。已选：
          {selected.map((value) => `r${value}`).join("、")}
        </p>
      )}
      <Loading
        {...query}
        empty={!query.data?.items.length}
        retry={query.reload}
      />
      <div className="connection-revision-list">
        {query.data?.items.map((item) => (
          <div key={item.revision} className="connection-revision-row">
            {!readOnly ? (
              <ChoiceRow
                label={`轮换验证 r${item.revision}`}
                aria-label={`轮换验证 r${item.revision} · ${item.credential_verified === true ? "当前凭据已验证" : item.credential_verified === false ? "当前凭据未验证" : "旧模式未记录验证"}`}
                description={`${ConnectionPresentation.kind(item.kind, item.config.doris_version)} · ${item.revision === current ? "当前修订，轮换时必须验证；" : "历史修订；"}${item.credential_verified === true ? "当前凭据已验证" : item.credential_verified === false ? "当前凭据未验证" : "旧模式未记录验证"}`}
                disabled={
                  disabled ||
                  item.revision === current ||
                  (!selected.includes(item.revision) && selected.length >= 100)
                }
                checked={
                  item.revision === current || selected.includes(item.revision)
                }
                onChange={(event) =>
                  onChange(
                    event.target.checked
                      ? [...selected, item.revision]
                      : selected.filter((value) => value !== item.revision),
                  )
                }
                trailing={
                  <>
                    <span>
                      {item.revision === current && <Status value="必选" />}
                    </span>
                    <Button
                      variant="quiet"
                      onClick={() => setReading(item)}
                    >{`查看 r${item.revision} 公开配置`}</Button>
                  </>
                }
              />
            ) : (
              <div className="connection-revision-read">
                <strong>修订 r{item.revision}</strong>
                <span>
                  {ConnectionPresentation.kind(
                    item.kind,
                    item.config.doris_version,
                  )}
                </span>
                <Button
                  variant="quiet"
                  onClick={() => setReading(item)}
                >{`查看 r${item.revision} 公开配置`}</Button>
              </div>
            )}
          </div>
        ))}
      </div>
      <FormDialog
        open={reading !== undefined}
        title={`r${reading?.revision} · 公开连接配置`}
        contextKey={`${connectionId}:${reading?.revision}`}
        onClose={() => setReading(undefined)}
      >
        {reading && (
          <div className="connection-json-reading">
            <ConnectionConfigurationSummary
              kind={reading.kind}
              config={reading.config}
            />
            <JsonDetails title="完整公开配置 JSON" value={reading.config} />
          </div>
        )}
      </FormDialog>
      {query.data && (
        <Pagination
          pageSize={pageSize}
          onPageSizeChange={setPageSize}
          page={page}
          total={query.data.total}
          onChange={setPage}
        />
      )}
    </section>
  );
}
