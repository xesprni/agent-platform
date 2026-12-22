/** 绑定元数据只读缓存；优先复用目录，离页资源最多两个并发，不加载正文。 */
import { useEffect, useRef, useState } from "react";
import { errorMessage } from "../../api/client";
import { assetVersionsApi, type AssetMetadata } from "../resources/versions";

class SkillMetadataLimits {
  static readonly concurrentReads = 2;
  static readonly maximumBindings = 20;
}
export type SkillMetadataState =
  | { status: "ready"; value: AssetMetadata }
  | { status: "error"; message: string };
interface SkillMetadataOptions {
  ids: readonly string[];
  directory: readonly AssetMetadata[] | undefined;
  directoryLoading: boolean;
}

/** 缓存仅活在当前编辑器，最多保留20个绑定；移除/卸载即丢弃，错误需显式重试。 */
export function useSkillMetadata({
  ids,
  directory,
  directoryLoading,
}: SkillMetadataOptions) {
  const cache = useRef(new Map<string, SkillMetadataState>());
  const [entries, setEntries] = useState(new Map<string, SkillMetadataState>());
  const [retryEpoch, setRetryEpoch] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const boundIds = [...new Set(ids)].slice(
      0,
      SkillMetadataLimits.maximumBindings,
    );
    const retained = new Set(boundIds);
    for (const id of cache.current.keys()) {
      if (!retained.has(id)) cache.current.delete(id);
    }
    for (const item of directory ?? []) {
      if (retained.has(item.id)) {
        const { id, name, description, revision, enabled } = item;
        // 旧目录响应仍含正文，缓存只复制窄字段，避免随绑定长期保留大配置。
        cache.current.set(id, {
          status: "ready",
          value: { id, name, description, revision, enabled },
        });
      }
    }
    setEntries(new Map(cache.current));
    // 等待本页目录后再补查，避免已在本页的每个绑定也发详情请求。
    if (directoryLoading) return () => controller.abort();
    const missing = boundIds.filter((id) => !cache.current.has(id));
    let nextIndex = 0;
    const readNext = async () => {
      while (!controller.signal.aborted && nextIndex < missing.length) {
        const id = missing[nextIndex++];
        let state: SkillMetadataState;
        try {
          const value = await assetVersionsApi.metadata({
            kind: "skills",
            assetId: id,
            signal: controller.signal,
          });
          state = { status: "ready", value };
        } catch (cause) {
          if (controller.signal.aborted) return;
          state = { status: "error", message: errorMessage(cause) };
        }
        if (controller.signal.aborted) return;
        cache.current.set(id, state);
        setEntries(new Map(cache.current));
      }
    };
    for (
      let index = 0;
      index < Math.min(missing.length, SkillMetadataLimits.concurrentReads);
      index++
    ) {
      void readNext();
    }
    return () => controller.abort();
  }, [ids, directory, directoryLoading, retryEpoch]);
  return {
    entries,
    retry: (id: string) => {
      cache.current.delete(id);
      setRetryEpoch((value) => value + 1);
    },
  };
}
