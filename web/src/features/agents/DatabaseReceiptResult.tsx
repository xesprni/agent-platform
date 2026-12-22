/** 回执结果的只读投影和本地行分页；翻页不请求或重新执行SQL。 */
import { usePagination } from "../../hooks/usePagination";
import { DataTable, Pagination } from "../../components/ui";
import type { DatabaseExecutionResult } from "./databaseReceiptContracts";
import { ReceiptFields } from "./databaseReceiptDisplay";

class ReceiptColumnTypes {
  static readonly unknown = "unknown";
}

class ReceiptRowCounts {
  static readonly semantics = {
    matched: "匹配行数（不保证实际改变）",
    driver_reported: "驱动报告值",
    unknown: "未知",
  };
}

/** null影响行数保持未知，真实0保留；命令回执不渲染空行结果集。 */
export function DatabaseReceiptResult({
  result,
}: {
  result: DatabaseExecutionResult;
}) {
  const { page, setPage, pageSize, setPageSize } = usePagination();
  const rows = result.rows ?? [];
  const columns = result.columns ?? [];
  return (
    <>
      <ReceiptFields
        items={[
          {
            label: "结果类型",
            value: (
              <strong>
                {result.result_kind === "rows" ? "行结果集" : "命令回执"}
              </strong>
            ),
          },
          {
            label: "耗时",
            value:
              result.elapsed_ms === undefined
                ? "未提供"
                : `${result.elapsed_ms.toLocaleString("zh-CN", { maximumFractionDigits: 2 })} ms`,
          },
          { label: "影响行数", value: result.affected_rows ?? "未知" },
          {
            label: "行数含义",
            value:
              ReceiptRowCounts.semantics[
                result.rowcount_semantics ?? "unknown"
              ],
          },
          ...(result.result_kind === "rows" ||
          result.returned_rows !== undefined
            ? [{ label: "已返回行", value: result.returned_rows ?? "未提供" }]
            : []),
          ...(result.result_kind === "rows" || result.truncated !== undefined
            ? [
                {
                  label: "返回裁剪",
                  value:
                    result.truncated === undefined
                      ? "未提供"
                      : result.truncated
                        ? "已裁剪"
                        : "未裁剪",
                },
              ]
            : []),
        ]}
      />
      {result.result_kind === "rows" && (
        <section aria-label="返回数据" className="database-receipt-rows">
          <h4>返回数据</h4>
          {result.rows === undefined ? (
            <p className="database-receipt-note">服务端未返回行正文。</p>
          ) : !rows.length ? (
            <p className="database-receipt-empty">
              空结果集（0 行），属于行结果。
            </p>
          ) : (
            <>
              <DataTable
                label="数据库返回行"
                className="database-receipt-rows__table"
              >
                <thead>
                  <tr>
                    {columns.map((column, index) => (
                      <th key={`${column.name}:${index}`}>
                        {column.name}
                        {column.type !== ReceiptColumnTypes.unknown && (
                          <small>{column.type}</small>
                        )}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {rows
                    .slice(page * pageSize, (page + 1) * pageSize)
                    .map((row, index) => (
                      <tr key={index}>
                        {columns.map((column, columnIndex) => (
                          <td key={`${column.name}:${columnIndex}`}>
                            {column.name in row
                              ? JSON.stringify(row[column.name])
                              : "未返回"}
                          </td>
                        ))}
                      </tr>
                    ))}
                </tbody>
              </DataTable>
              <Pagination
                pageSize={pageSize}
                onPageSizeChange={setPageSize}
                page={page}
                total={rows.length}
                onChange={setPage}
              />
            </>
          )}
        </section>
      )}
    </>
  );
}
