/** 显式选择目录与修订后应用完整快照；请求取消及响应身份检查防止旧版本覆盖新选择。 */
import { useCallback, useState } from "react";
import {
  Button,
  Disclosure,
  Field,
  Select,
  Loading,
  Pagination,
  Feedback,
  JsonDetails,
} from "../../../components/ui";
import { usePagination } from "../../../hooks/usePagination";
import { useRequest } from "../../../hooks/useRequest";
import {
  resourceApi,
  assetVersionsApi,
  ResourceRevisionPicker,
} from "../../resources";
import {
  policyAssetBindingSchema,
  type PolicyAssetBinding,
} from "../../../api/llmContracts";
import { usePolicyInput } from "../PolicyDraftInputs";
import { errorMessage } from "../../../api/client";
import { onlyModelId } from "./draft";
export function AssetBindingPicker({
  kind,
  disabled,
  onApply,
}: {
  kind: "model-connections" | "skills";
  disabled: boolean;
  onApply: (binding: PolicyAssetBinding) => void;
}) {
  const { page, setPage, pageSize, setPageSize, pageSizeOptions } =
    usePagination();
  const [selection, setSelection] = useState<{
    id: string;
    revision: number;
    name: string;
  }>();
  const [error, setError] = useState("");
  usePolicyInput(Boolean(selection));
  const directory = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        resourceApi.list(kind, { page, pageSize }, signal),
      [kind, page, pageSize],
    ),
  );
  const detail = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        selection
          ? assetVersionsApi.detail({
              kind,
              assetId: selection.id,
              revision: selection.revision,
              signal,
            })
          : Promise.resolve(undefined),
      [kind, selection],
    ),
  );
  const current =
    detail.data?.asset_id === selection?.id &&
    detail.data?.revision === selection?.revision
      ? detail.data
      : undefined;
  const label = kind === "skills" ? "Skill" : "模型连接";
  const uniqueId =
    current && kind === "model-connections"
      ? onlyModelId(current.config)
      : undefined;
  const unavailable =
    !directory.loading &&
    !directory.error &&
    !directory.data?.items.some((item) => item.enabled);
  const hasPages =
    directory.data &&
    (page > 0 || directory.data.total > Math.min(...pageSizeOptions));
  return (
    <div className="policy-llm-picker">
      <Field label={kind === "skills" ? "选择 Skill" : "选择模型连接"}>
        <Select
          disabled={disabled}
          searchable
          searchPlaceholder={`搜索本页${label}`}
          value={selection?.id ?? ""}
          onChange={(event) => {
            const asset = directory.data?.items.find(
              (item) => item.id === event.target.value,
            );
            setSelection(
              asset
                ? { id: asset.id, revision: asset.revision, name: asset.name }
                : undefined,
            );
            setError("");
          }}
        >
          <option value="">
            {selection
              ? "取消本次选择"
              : kind === "skills"
                ? "选择已启用的技能"
                : "选择已启用的模型连接（必选）"}
          </option>
          {selection &&
            !directory.data?.items.some((item) => item.id === selection.id) && (
              <option value={selection.id}>{selection.name}（未在本页）</option>
            )}
          {directory.data?.items.map((item) => (
            <option key={item.id} value={item.id} disabled={!item.enabled}>
              {item.name}
              {!item.enabled ? "（已停用）" : ""}
            </option>
          ))}
        </Select>
      </Field>
      <Loading {...directory} retry={directory.reload} />
      {directory.data && unavailable && (
        <div className="toolbar">
          <small className="muted">
            {directory.data.total > pageSize || page > 0
              ? `本页没有可选的${label}，请切换分页。`
              : `请先在“${kind === "skills" ? "技能管理" : "大模型管理"}”中创建或启用${label}。`}
          </small>
          <Button variant="quiet" onClick={directory.reload}>
            刷新目录
          </Button>
        </div>
      )}
      {directory.data && hasPages && (
        <Pagination
          page={page}
          pageSize={pageSize}
          total={directory.data.total}
          onChange={setPage}
          onPageSizeChange={setPageSize}
        />
      )}
      {selection && (
        <>
          <Disclosure title={`更换${label}版本`} deferMount>
            <fieldset disabled={disabled}>
              <ResourceRevisionPicker
                kind={kind}
                assetId={selection.id}
                revision={selection.revision}
                label={`${label}修订`}
                onChange={(revision) =>
                  setSelection({ ...selection, revision })
                }
              />
            </fieldset>
          </Disclosure>
          <Loading {...detail} retry={detail.reload} />
          <div className="toolbar">
            <small className="muted">
              固定 r{selection.revision}
              {uniqueId && ` · 将使用 ${uniqueId}`}
            </small>
            <Button
              variant="primary"
              disabled={disabled || detail.loading || !current}
              onClick={() => {
                if (!current) return;
                try {
                  const { asset_id, revision, digest, config } = current;
                  onApply(
                    policyAssetBindingSchema.parse({
                      asset_id,
                      revision,
                      digest,
                      config,
                    }),
                  );
                  setSelection(undefined);
                  setError("");
                } catch (cause) {
                  setError(errorMessage(cause));
                }
              }}
            >
              {kind === "skills" ? "添加 Skill 修订" : "绑定模型修订"}
            </Button>
            <Button
              disabled={disabled}
              variant="quiet"
              onClick={() => {
                setSelection(undefined);
                setError("");
              }}
            >
              取消
            </Button>
          </div>
          {current && (
            <JsonDetails
              title={`查看待绑定完整快照 · ${current.digest.slice(0, 12)}`}
              value={current.config}
            />
          )}
        </>
      )}
      {error && <Feedback placement="inline" error={error} />}
    </div>
  );
}
