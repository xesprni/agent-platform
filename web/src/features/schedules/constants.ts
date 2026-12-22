/** 计划表单默认值与输入上限；保持与服务端 Schedule / Scan 契约一致。 */
export class ScheduleDefaults {
  static readonly windowSeconds = 3600;
  static readonly intervalSeconds = 300;
  static readonly timeoutSeconds = 120;
  static readonly maxAttempts = 3;
  static readonly maxNameLength = 160;
  static readonly maxCronLength = 120;
  static readonly maxContentLength = 20000;
  static readonly maxTimeoutSeconds = 86400;
  static readonly attemptsLimit = 20;
  static readonly maxWindowSeconds = 31536000;
}

export class ScanDefaults {
  static readonly batchSize = 100;
  static readonly maxBatches = 10;
  static readonly timeoutSeconds = 10;
  static readonly batchSizeLimit = 1000;
  static readonly batchesLimit = 100;
  static readonly minTimeoutSeconds = 0.001;
  static readonly maxTimeoutSeconds = 300;
  static readonly eventIdLength = 160;
}
