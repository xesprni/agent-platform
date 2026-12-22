/** 数据操作编辑器和节点库共用的初始预算，不改变执行时的服务端约束。 */
export class OperationDefaults {
  static readonly timeoutSeconds = 10;
  static readonly maxRows = 1000;
  static readonly maxBytes = 1048576;
  static readonly probeFreshnessSeconds = 60;
}
