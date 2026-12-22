/** 按当前业务图读取依赖；定位与未应用输入保护交由画布宿主处理。 */
import { Drawer } from "../../components/overlay/Drawer";
import { Button } from "../../components/ui";
import type { BindingDependency } from "./graphAdapter";

interface PolicyDependenciesDrawerProps {
  open: boolean;
  dependencies: readonly BindingDependency[];
  onClose: () => void;
  onLocate: (nodeId: string) => void;
}

export function PolicyDependenciesDrawer({
  open,
  dependencies,
  onClose,
  onLocate,
}: PolicyDependenciesDrawerProps) {
  return (
    <Drawer
      open={open}
      size="medium"
      title={`数据依赖 · ${dependencies.length} 组`}
      description="绑定输入字段后会自动连线。点击下方依赖可定位目标节点。"
      onClose={onClose}
    >
      <p className="muted">
        删除连线会移除这条线的执行依赖和字段绑定。需要恢复时，请在节点配置中重新绑定输入。
      </p>
      {dependencies.length === 0 ? (
        <p className="muted" role="status">
          暂无节点间数据依赖。配置节点输入绑定后，依赖会显示在这里。
        </p>
      ) : (
        <ul className="policy-dependency-list" aria-label="节点数据依赖">
          {dependencies.map((dependency) => (
            <li
              key={JSON.stringify([dependency.source, dependency.target])}
              className="policy-dependency-item"
            >
              <Button
                className="policy-dependency-target"
                aria-label={`定位 ${dependency.target} 节点（来源 ${dependency.source}）`}
                onClick={() => onLocate(dependency.target)}
              >
                {dependency.source} → {dependency.target}
              </Button>
              <p className="muted">绑定字段：{dependency.fields.join("、")}</p>
            </li>
          ))}
        </ul>
      )}
    </Drawer>
  );
}
