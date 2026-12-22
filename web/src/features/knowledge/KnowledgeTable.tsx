import { Link } from "react-router-dom";
import {
  Button,
  DataTable,
  EllipsisText,
  RowActions,
  Status,
} from "../../components/ui";
import type { KnowledgeArticle, KnowledgeBase } from "./api";
export type Row = KnowledgeBase | KnowledgeArticle;
export type Confirmation = { item: Row; action: "toggle" | "delete" };
export function KnowledgeTable({
  base,
  items,
  editable,
  onEdit,
  onConfirm,
  onDetail,
}: {
  base?: KnowledgeBase;
  items: Row[];
  editable: boolean;
  onEdit: (item: Row) => void;
  onConfirm: (operation: Confirmation) => void;
  onDetail: (item: KnowledgeArticle) => void;
}) {
  return (
    <DataTable
      label={base ? "知识条目目录" : "知识库目录"}
      className="kb-directory kb-table"
      fixedColumns="both"
      density="comfortable"
    >
      <colgroup>
        {base ? (
          <>
            <col style={{ width: "25%" }} />
            <col style={{ width: "30%" }} />
            <col style={{ width: "17%" }} />
          </>
        ) : (
          <>
            <col style={{ width: "25%" }} />
            <col style={{ width: "35%" }} />
            <col style={{ width: "8%" }} />
          </>
        )}
        <col style={{ width: "7%" }} />
        <col style={{ width: "8%" }} />
        <col />
      </colgroup>
      <thead>
        <tr>
          {(base
            ? ["标准问题", "答复内容", "资料来源"]
            : ["知识库名称", "说明", "条目数"]
          )
            .concat(["修订", "状态", "操作"])
            .map((h) => (
              <th key={h} scope="col">
                {h}
              </th>
            ))}
        </tr>
      </thead>
      <tbody>
        {items.map((item) => {
          const isArticle = "question" in item;
          const name = isArticle ? item.question : item.name;
          return (
            <tr key={item.id}>
              <td>
                {isArticle ? (
                  <Button
                    variant="quiet"
                    className="kb-read"
                    aria-label={`查看${name}`}
                    onClick={() => onDetail(item)}
                  >
                    <EllipsisText text={name} />
                  </Button>
                ) : (
                  <Link
                    className="kb-link"
                    to={"/knowledge-bases/" + encodeURIComponent(item.id)}
                  >
                    <EllipsisText text={name} />
                  </Link>
                )}
              </td>
              <td>
                <EllipsisText
                  text={(isArticle ? item.answer : item.description) || "—"}
                />
              </td>
              <td>
                {isArticle ? (
                  <EllipsisText text={item.source || "—"} />
                ) : (
                  item.article_count
                )}
              </td>
              <td>r{item.revision}</td>
              <td>
                <Status
                  value={item.enabled ? "ENABLED" : "DISABLED"}
                  label={item.enabled ? "已启用" : "已停止"}
                  tone={item.enabled ? "success" : "warning"}
                />
              </td>
              <td className="kb-operation-cell">
                <RowActions>
                  {editable ? (
                    <>
                      <Button
                        data-action-tone="info"
                        aria-label={`编辑${name}`}
                        onClick={() => onEdit(item)}
                      >
                        编辑
                      </Button>
                      <Button
                        data-action-tone={item.enabled ? "warning" : "success"}
                        aria-label={`${item.enabled ? "停止" : "启用"}${name}`}
                        onClick={() => onConfirm({ item, action: "toggle" })}
                      >
                        {item.enabled ? "停止" : "启用"}
                      </Button>
                      <Button
                        data-action-tone="danger"
                        aria-label={`删除${name}`}
                        onClick={() => onConfirm({ item, action: "delete" })}
                      >
                        删除
                      </Button>
                    </>
                  ) : isArticle ? (
                    <Button
                      aria-label={`查看${name}`}
                      onClick={() => onDetail(item)}
                    >
                      查看
                    </Button>
                  ) : (
                    <Link
                      aria-label={`查看${name}`}
                      to={"/knowledge-bases/" + encodeURIComponent(item.id)}
                    >
                      查看
                    </Link>
                  )}
                </RowActions>
              </td>
            </tr>
          );
        })}
      </tbody>
    </DataTable>
  );
}
