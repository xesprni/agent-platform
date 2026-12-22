/** 一个连接的一次成功回执对应一个抽屉。参数就地展开，搜索和翻页不再请求远端。 */
import { useState } from "react";
import { Wrench } from "lucide-react";
import {
  Button,
  Disclosure,
  Drawer,
  Input,
  JsonView,
  MetadataList,
  Pagination,
} from "../../components/ui";
import { usePagination } from "../../hooks/usePagination";
import type { RemoteTool } from "./mcpConnections";

interface McpToolCatalogProps {
  name: string;
  tools: RemoteTool[];
}

export function McpToolCatalog({ name, tools }: McpToolCatalogProps) {
  const [open, setOpen] = useState(false);
  if (!tools.length)
    return (
      <span role="status" className="muted">
        0 个可用工具
      </span>
    );
  return (
    <>
      <Button
        icon={<Wrench size={15} aria-hidden="true" />}
        aria-haspopup="dialog"
        onClick={() => setOpen(true)}
      >
        查看工具（{tools.length}）
      </Button>
      <Drawer
        open={open}
        title={`${name} · 工具列表`}
        description={`本次测试发现 ${tools.length} 个可用工具，展开工具可查看输入参数。`}
        size="medium"
        onClose={() => setOpen(false)}
      >
        <ToolList tools={tools} />
      </Drawer>
    </>
  );
}

function ToolList({ tools }: { tools: RemoteTool[] }) {
  const [query, setQuery] = useState("");
  const pagination = usePagination();
  const term = query.toLowerCase().trim();
  const filtered = tools.filter((tool) =>
    [tool.name, tool.category, tool.summary, tool.description].some((value) =>
      value?.toLowerCase().includes(term),
    ),
  );
  const offset = pagination.page * pagination.pageSize;
  const visible = filtered.slice(offset, offset + pagination.pageSize);
  return (
    <div className="mcp-catalog">
      <Input
        type="search"
        aria-label="搜索工具"
        placeholder="搜索工具名称、分类或说明"
        value={query}
        onChange={(event) => {
          setQuery(event.target.value);
          pagination.setPage(0);
        }}
      />
      {!visible.length && (
        <p role="status" className="muted">
          没有匹配的工具
        </p>
      )}
      {visible.map((tool) => (
        <Disclosure
          key={tool.name}
          title={tool.name}
          description={[tool.category, tool.summary || tool.description]
            .filter(Boolean)
            .join(" · ")}
          keepMounted={false}
        >
          {tool.wire_name && (
            <MetadataList
              items={[{ label: "调用标识", value: tool.wire_name }]}
            />
          )}
          {tool.summary && tool.description && (
            <p className="mcp-tool-description">{tool.description}</p>
          )}
          <h3>输入参数</h3>
          <JsonView value={tool.inputSchema} />
        </Disclosure>
      ))}
      {filtered.length > 0 && (
        <Pagination
          page={pagination.page}
          pageSize={pagination.pageSize}
          total={filtered.length}
          onChange={pagination.setPage}
          onPageSizeChange={pagination.setPageSize}
          pageSizeOptions={pagination.pageSizeOptions}
        />
      )}
    </div>
  );
}
