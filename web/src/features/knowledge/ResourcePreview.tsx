/** 预览仅请求当前层，层级或文档变化时取消前次读取。 */
import { useCallback, useId, useState } from "react";
import { FileText, RefreshCw, Trash2 } from "lucide-react";
import {
  ConfirmationDialog,
  IconButton,
  Loading,
  MarkdownPreview,
  Tabs,
} from "../../components/ui";
import { DiagnosticText } from "../../components/DebugMode";
import { useRequest } from "../../hooks/useRequest";
import { spaceApi, labelOf, type Space, type Layer } from "./spaceApi";

interface Props {
  space: Space;
  uri: string;
  writable: boolean;
  onDelete: () => void;
}
export function ResourcePreview({ space, uri, writable, onDelete }: Props) {
  const panelId = useId();
  const [layer, setLayer] = useState<Layer>("L0");
  const [removing, setRemoving] = useState(false);
  const preview = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        spaceApi.preview(space.id, { path: uri, layer }, signal),
      [space.id, uri, layer],
    ),
  );
  const item = preview.data;
  const name = labelOf(space, uri);
  return (
    <section className="ov-preview" aria-label="文档预览">
      <header className="ov-toolbar">
        <h2>
          <FileText size={17} aria-hidden="true" /> {name}
        </h2>
        <IconButton label="刷新预览" variant="quiet" onClick={preview.reload}>
          <RefreshCw size={15} aria-hidden="true" />
        </IconButton>
        {writable && uri !== space.root && (
          <IconButton
            label="删除当前资源"
            variant="quiet"
            onClick={() => setRemoving(true)}
          >
            <Trash2 size={16} aria-hidden="true" />
          </IconButton>
        )}
      </header>
      <div className="ov-uri">{uri}</div>
      <Tabs<Layer>
        label="预览层级"
        panelId={panelId}
        items={[
          { value: "L0", label: "摘要 L0" },
          { value: "L1", label: "概览 L1" },
          { value: "L2", label: "全文 L2" },
        ]}
        value={layer}
        onChange={setLayer}
      />
      <div
        role="tabpanel"
        tabIndex={0}
        id={panelId}
        aria-label={"文档预览 " + layer}
      >
        {preview.loading && <Loading loading />}
        {preview.error && (
          <p role="alert">
            <DiagnosticText value={preview.error} />
          </p>
        )}
        {item?.state === "directory" && (
          <p className="ov-hint">
            目录没有全文。请选择下方的文件，或阅读目录概览。
          </p>
        )}
        {item?.state === "missing" && (
          <p className="ov-hint">
            此层暂不可用，可能尚未生成索引。请稍后刷新预览。
          </p>
        )}
        {item?.state === "available" && (
          <>
            {item.source_uri !== uri && (
              <p className="ov-hint">
                此文件的概览来自父目录「{labelOf(space, item.source_uri)}」。
              </p>
            )}
            <MarkdownPreview text={item.text} />
          </>
        )}
      </div>
      <ConfirmationDialog
        tone="danger"
        open={removing}
        contextKey={[space.id, space.revision, "remove", uri].join(":")}
        title="删除资源"
        description={
          <span className="ov-danger">
            将删除「{uri.slice(space.root.length + 1)}
            」和其中的全部文件。索引更新可能稍有延迟。
          </span>
        }
        confirmLabel="确认删除"
        onClose={() => setRemoving(false)}
        onConfirm={async () => {
          await spaceApi.deleteEntry(space.id, uri);
          onDelete();
        }}
      />
    </section>
  );
}
