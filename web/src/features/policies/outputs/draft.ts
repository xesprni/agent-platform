/** 历史 MySQL 目标的显式草稿纠正；只返回副本，保留其他字段和原始版本事实。 */
import type { ResultOutput } from "../../../api/resultOutputContracts";
export function isLegacyMysqlOutput(output: ResultOutput): boolean {
  return output.kind === "mysql" && output.connection_ref != null;
}
export function applicationMysqlOutput(output: ResultOutput): ResultOutput {
  if (!isLegacyMysqlOutput(output)) return output;
  const next = { ...output };
  delete next.connection_ref;
  return next;
}
