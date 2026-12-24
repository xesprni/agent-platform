import { DebugOnly, useDebugMode } from "../../components/DebugMode";
/** 完整资源历史按元数据分页；正文只加载用户选定版本，不将当前配置冒充历史。 */
import { usePagination } from "../../hooks/usePagination";
import {
  Button,
  DataTable,
  JsonDetails,
  Loading,
  Pagination,
  Tooltip,
} from "../../components/ui";
import { useCallback, useState } from "react";

import { useRequest } from "../../hooks/useRequest";
import type { ResourceKind } from "./types";
import { assetVersionsApi, type AssetVersionSelection } from "./versions";
import { SkillContentView } from "./SkillContent";
import { skillPackageSchema } from "./skillPackage";
import { SkillRevisionComparison } from "./SkillRevisionComparison";

export function ResourceHistory({
  kind,
  assetId,
  name,
}: {
  kind: ResourceKind;
  assetId: string;
  name: string;
}) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const [revision, setRevision] = useState<number>();
  const [baseline, setBaseline] = useState<number>();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        assetVersionsApi.options({ kind, assetId, page, pageSize, signal }),
      [kind, assetId, page, pageSize],
    ),
  );
  return (
    <section className="resource-history" aria-label={`${name}版本历史`}>
      <h3>{name} · 版本历史</h3>
      <p className="muted">
        选择修订后查看固定内容。查看历史不会修改当前资源或已有绑定。
      </p>
      <div className="resource-history-directory">
        <Loading
          {...query}
          empty={!query.data?.items.length}
          retry={query.reload}
        />
        {query.data && (
          <>
            <DataTable label="资源修订">
              <thead>
                <tr>
                  <th>修订</th>
                  <th>创建时间（UTC）</th>
                  <DebugOnly>
                    <th>摘要</th>
                  </DebugOnly>
                  <th>内容</th>
                </tr>
              </thead>
              <tbody>
                {query.data.items.map((item) => (
                  <tr key={item.revision}>
                    <td>r{item.revision}</td>
                    <td>
                      <time>{item.created_at}</time>
                    </td>
                    <DebugOnly>
                      {" "}
                      <td>
                        <Tooltip content={item.digest}>
                          <code tabIndex={0}>{item.digest.slice(0, 12)}</code>
                        </Tooltip>
                      </td>
                    </DebugOnly>
                    <td>
                      <Button
                        type="button"
                        onClick={() => setRevision(item.revision)}
                      >
                        查看修订 {item.revision}
                      </Button>
                      {kind === "skills" && (
                        <Button
                          type="button"
                          onClick={() => setBaseline(item.revision)}
                        >
                          设 r{item.revision} 为比较基线
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </DataTable>
            <Pagination
              pageSize={pageSize}
              onPageSizeChange={setPageSize}
              page={page}
              total={query.data.total}
              onChange={setPage}
            />
          </>
        )}
      </div>
      {kind === "skills" && baseline !== undefined && revision !== undefined ? (
        <section>
          <Button variant="quiet" onClick={() => setBaseline(undefined)}>
            清除比较基线
          </Button>
          <SkillRevisionComparison
            key={`${assetId}:${baseline}:${revision}`}
            assetId={assetId}
            before={baseline}
            after={revision}
          />
        </section>
      ) : (
        <div className="resource-history-readings">
          {kind === "skills" && baseline !== undefined && (
            <section>
              <h4>比较基线 r{baseline}</h4>
              <Button variant="quiet" onClick={() => setBaseline(undefined)}>
                清除比较基线
              </Button>
              <ResourceRevisionContent
                key={`baseline:${assetId}:${baseline}`}
                kind={kind}
                assetId={assetId}
                revision={baseline}
              />
            </section>
          )}
          {revision !== undefined && (
            <ResourceRevisionContent
              key={`${kind}:${assetId}:${revision}`}
              kind={kind}
              assetId={assetId}
              revision={revision}
            />
          )}
        </div>
      )}
    </section>
  );
}

/** 复用于绑定预览；旧版本不可用时明确报错，不静默替换为最新正文。 */
export function ResourceRevisionContent({
  kind,
  assetId,
  revision,
}: AssetVersionSelection) {
  const { enabled } = useDebugMode();
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        assetVersionsApi.detail({ kind, assetId, revision, signal }),
      [kind, assetId, revision],
    ),
  );
  const skillPackage =
    kind === "skills" && query.data
      ? skillPackageSchema.safeParse(query.data.config)
      : undefined;
  return (
    <section
      className="resource-revision-content"
      aria-label={`修订 ${revision} 内容`}
    >
      <h4>修订 {revision} · 固定内容</h4>
      <Loading {...query} retry={query.reload} />
      {query.data && (
        <>
          <DebugOnly>
            {" "}
            <p className="muted">
              摘要 <code>{query.data.digest}</code>
            </p>
          </DebugOnly>
          {skillPackage?.success && (
            <SkillContentView
              text={skillPackage.data.content}
              files={skillPackage.data.files}
              documentKey={`skill:${assetId}:${revision}`}
            />
          )}
          {skillPackage && !skillPackage.success && (
            <p role="alert">文件包格式无法解析，请查看配置内容。</p>
          )}
          <JsonDetails
            business
            title={`查看修订 ${revision} ${enabled ? "原始配置" : "配置内容"}`}
            value={query.data.config}
          />
        </>
      )}
    </section>
  );
}
