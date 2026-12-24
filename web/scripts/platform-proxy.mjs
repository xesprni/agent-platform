/** HTTP 与 WebSocket 共用段边界和原始路径检查，拒绝跨前缀穿越。 */
export function platformProxy(target) {
  function bypass({ url }) {
    // 与部署代理保持一致，仅检查路径，不将查询串中的编码当成路径。
    const [path] = (url ?? "").split("?", 1);
    if (/\/\.\.(?:\/|$)|%2e|%2f|%5c|%25|\\/i.test(path)) return false;
  }
  return {
    "^/admin/platform(?:/|$)": { target, bypass },
    "^/rpc-api/platform(?:/|$)": { target, bypass, ws: true },
  };
}
