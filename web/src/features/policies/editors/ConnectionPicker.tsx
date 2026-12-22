/** 显式应用登记连接的公开修订快照；取消选择不修改父草稿，也不追踪 latest。 */
import { OverlayPresence } from "../../../components/overlay/OverlayPresence";
import { usePagination } from "../../../hooks/usePagination";
import { useCallback, useState } from "react";
import { z } from "zod";
import { api } from "../../../api/client";
import {
  connectionSnapshotSchema,
  listSchema,
  type PolicyBundle,
} from "../../../api/contracts";
import {
  Button,
  Select,
  Field,
  Loading,
  Pagination,
} from "../../../components/ui";
import { Drawer } from "../../../components/overlay/Drawer";
import { useRequest } from "../../../hooks/useRequest";
import { usePolicyInput } from "../PolicyDraftInputs";
const registeredSchema = connectionSnapshotSchema.extend({
  name: z.string(),
  enabled: z.boolean().optional(),
});
interface Props {
  bundle: PolicyBundle;
  selected: string;
  onChange: (bundle: PolicyBundle, key: string) => void;
  disabled: boolean;
  connectionKind?: PolicyBundle["connections"][string]["kind"];
}

export function ConnectionPicker(props: Props) {
  const [open, setOpen] = useState(false);
  return (
    <section className="policy-editor-section">
      <Field label="包内固定连接">
        <Select
          disabled={props.disabled}
          value={props.selected}
          onChange={(event) => props.onChange(props.bundle, event.target.value)}
        >
          <option value="">请选择</option>
          {Object.entries(props.bundle.connections)
            .filter(
              ([, item]) =>
                !props.connectionKind || item.kind === props.connectionKind,
            )
            .map(([key, item]) => (
              <option key={key} value={key}>
                {key} · {item.kind} r{item.revision}
              </option>
            ))}
        </Select>
      </Field>
      <Button disabled={props.disabled} onClick={() => setOpen(true)}>
        从登记连接添加固定快照
      </Button>
      {!props.disabled && (
        <OverlayPresence>
          {open && (
            <RegisteredConnectionPicker
              {...props}
              onClose={() => setOpen(false)}
            />
          )}
        </OverlayPresence>
      )}
      <p className="muted">
        已固定的修订不会随连接更新；仅保存公开配置与凭据引用。
      </p>
    </section>
  );
}

function RegisteredConnectionPicker({
  bundle,
  connectionKind,
  onChange,
  onClose,
}: Props & { onClose: () => void }) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const [selected, setSelected] = useState<z.infer<typeof registeredSchema>>();
  usePolicyInput(Boolean(selected));
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) =>
        api.request(
          `/connections?offset=${page * pageSize}&limit=${pageSize}`,
          listSchema(registeredSchema),
          { signal },
        ),
      [page, pageSize],
    ),
  );
  return (
    <Drawer
      open
      title="选择固定连接修订"
      size="medium"
      dirty={Boolean(selected)}
      onClose={onClose}
      description="应用所选的公开修订到本地候选，保存草稿后才形成服务端修订。"
      footer={
        <Button
          disabled={!selected}
          onClick={() => {
            if (
              !selected ||
              selected.enabled === false ||
              (connectionKind && selected.kind !== connectionKind)
            )
              return;
            const key = `${selected.id}@r${selected.revision}`;
            const snapshot = {
              id: selected.id,
              revision: selected.revision,
              kind: selected.kind,
              config: selected.config,
              secret_ref: selected.secret_ref,
            };
            onChange(
              {
                ...bundle,
                connections: { ...bundle.connections, [key]: snapshot },
              },
              key,
            );
            onClose();
          }}
        >
          应用固定修订
        </Button>
      }
    >
      <Loading
        {...query}
        empty={!query.data?.items.length}
        retry={query.reload}
      />
      <Field label="登记连接当前修订">
        <Select
          value={selected?.id ?? ""}
          disabled={query.loading}
          onChange={(event) =>
            setSelected(
              query.data?.items.find((item) => item.id === event.target.value),
            )
          }
        >
          <option value="">选择当前修订</option>
          {selected &&
            !query.data?.items.some((item) => item.id === selected.id) && (
              <option value={selected.id}>
                {selected.name} · r{selected.revision}（已选）
              </option>
            )}
          {query.data?.items.map((item) => (
            <option
              key={item.id}
              value={item.id}
              disabled={
                item.enabled === false ||
                Boolean(connectionKind && item.kind !== connectionKind)
              }
            >
              {item.name} · {item.kind} r{item.revision}
              {item.enabled === false ? "（已停用）" : ""}
            </option>
          ))}
        </Select>
      </Field>
      {selected && (
        <p role="status">
          将固定 {selected.name} · r{selected.revision}
        </p>
      )}
      {query.data && (
        <Pagination
          pageSize={pageSize}
          onPageSizeChange={setPageSize}
          page={page}
          total={query.data.total}
          onChange={setPage}
        />
      )}
    </Drawer>
  );
}
