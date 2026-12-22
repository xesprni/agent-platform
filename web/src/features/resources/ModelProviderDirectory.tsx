import { Link } from "react-router-dom";
import { ArrowUpRight } from "lucide-react";
import { Loading } from "../../components/ui";
import { withReturnTo } from "../../hooks/useListLocation";
import { useRequest } from "../../hooks/useRequest";
import { resourceApi } from "./api";
import type { ModelPreset } from "./modelProviders";

export const useModelProviderCatalog = () => useRequest(resourceApi.providers);

export function ModelProviderDirectory({
  presets,
  source,
  editable,
  loading,
  error,
  retry,
}: {
  presets: ModelPreset[];
  source: string;
  editable: boolean;
  loading: boolean;
  error: string;
  retry: () => void;
}) {
  return (
    <section className="model-provider-directory" aria-label="可接入厂商">
      <h2>可接入厂商</h2>
      <Loading loading={loading} error={error} retry={retry} />
      <ul className="model-provider-grid">
        {presets.map((item) => {
          const count = item.connection_count;
          const caption = count === 0 ? "未创建连接" : `${count} 个连接`;
          const body = (
            <>
              <strong>{item.name}</strong>
              <small>{caption}</small>
              {editable && <ArrowUpRight size={14} aria-hidden="true" />}
            </>
          );
          return (
            <li key={item.id}>
              {editable ? (
                <Link
                  aria-label={`配置 ${item.name}，${caption}`}
                  to={withReturnTo(
                    `/model-connections/new?preset_id=${encodeURIComponent(item.id)}`,
                    source,
                  )}
                >
                  {body}
                </Link>
              ) : (
                <div>{body}</div>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
