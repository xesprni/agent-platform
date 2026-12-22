import { useMemo, useState } from "react";
import { z } from "zod";
import { api } from "../../api/client";
import { Button, Feedback, Field, Input, Select } from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";

const routerModels = z.object({
  items: z.array(z.object({ id: z.string().min(1), name: z.string() })),
  total: z.number().int().nonnegative(),
});
const load = (signal: AbortSignal) =>
  api.request("/model-providers/openrouter/models", routerModels, { signal });

export function OpenRouterModelPicker(props: {
  value: string;
  onChange: (ids: string) => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="openrouter-picker">
      <Button aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? "收起官方模型目录" : "从官方目录选择模型"}
      </Button>
      {open && <Picker {...props} />}
    </div>
  );
}

function Picker({
  value,
  onChange,
}: {
  value: string;
  onChange: (ids: string) => void;
}) {
  const query = useRequest(load);
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState("");
  const items = useMemo(() => {
    const term = search.trim().toLowerCase();
    return (
      query.data?.items.filter((m) =>
        `${m.id} ${m.name}`.toLowerCase().includes(term),
      ) ?? []
    );
  }, [search, query.data]);
  const ids = value
    .split(",")
    .map((id) => id.trim())
    .filter(Boolean);
  return (
    <div className="openrouter-picker-controls">
      {query.loading && <p role="status">正在读取 OpenRouter 官方模型目录…</p>}
      <Feedback placement="inline" error={query.error} retry={query.reload} />
      {query.data && (
        <>
          <Field label="搜索官方模型">
            <Input
              type="search"
              value={search}
              placeholder="按模型名称或 ID 搜索"
              onChange={(e) => {
                setSearch(e.target.value);
                setSelected("");
              }}
            />
          </Field>
          <Field label="OpenRouter 模型" hint={`共匹配 ${items.length} 个模型`}>
            <Select
              value={selected}
              onChange={(e) => setSelected(e.target.value)}
            >
              <option value="">
                {items.length ? "选择模型" : "暂无匹配模型"}
              </option>
              {items.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.name} · {m.id}
                </option>
              ))}
            </Select>
          </Field>
          <Button
            disabled={!selected || ids.includes(selected)}
            onClick={() => onChange([...ids, selected].join(", "))}
          >
            {selected && ids.includes(selected) ? "已添加" : "添加到连接"}
          </Button>
        </>
      )}
    </div>
  );
}
