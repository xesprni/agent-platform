/** 旧授权深链只解释兼容边界；没有授权 GET，不伪造数据或继续引导账号模式填写矩阵。 */
import { Link } from "react-router-dom";
import { Panel } from "../../components/ui";
import { withReturnTo } from "../../hooks/useListLocation";

export function DorisGrants({
  connectionId,
  backTo,
}: {
  connectionId: string;
  backTo: string;
}) {
  return (
    <Panel title="旧协议兼容说明">
      <p>
        此入口属于旧版 doris.query
        的库表列授权协议，已有授权历史和旧运行继续保留。服务端没有授权读取接口，此处不展示推测的授权内容。
      </p>
      <p>
        新的数据库账号执行按账号真实权限工作，默认数据库仅是可选命名空间，无需配置表列授权矩阵或隔离许可。请在
        Agent 配置中选择数据库账号执行绑定，并保存、审核发布新修订。
      </p>
      <Link
        className="ui-button ui-button--primary ui-header-action"
        to={withReturnTo(
          `/connections/${encodeURIComponent(connectionId)}`,
          backTo,
        )}
      >
        返回连接详情
      </Link>
    </Panel>
  );
}
