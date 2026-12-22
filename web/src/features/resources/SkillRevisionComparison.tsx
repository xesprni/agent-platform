/** 精确读取两个固定修订，一次包请求后在本地切文件，失败不回退latest。 */
import { useCallback } from "react";
import { Loading } from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { assetVersionsApi } from "./versions";
import { skillPackageSchema } from "./skillPackage";
import { SkillPackageComparison } from "./SkillPackageComparison";

export function SkillRevisionComparison({
  assetId,
  before,
  after,
}: {
  assetId: string;
  before: number;
  after: number;
}) {
  const query = useRequest(
    useCallback(
      async (signal: AbortSignal) => {
        const revisions = await Promise.all(
          [before, after].map((revision) =>
            assetVersionsApi.detail({
              kind: "skills",
              assetId,
              revision,
              signal,
            }),
          ),
        );
        return {
          before: skillPackageSchema.parse(revisions[0].config),
          after: skillPackageSchema.parse(revisions[1].config),
        };
      },
      [assetId, before, after],
    ),
  );
  return (
    <section aria-label="技能版本比较">
      <h4>
        r{before} → r{after}
      </h4>
      <p className="muted">
        − 为原修订内容，+ 为目标修订内容。比较不会改变绑定。
      </p>
      <Loading {...query} retry={query.reload} />
      {query.data && (
        <SkillPackageComparison
          {...query.data}
          documentKey={`skill-diff:${assetId}:${before}:${after}`}
          beforeRevision={before}
          afterRevision={after}
        />
      )}
    </section>
  );
}
