/** 灰度动作和基点上限来自发布协议，通过 api:generate 更新。 */
export const rolloutActions = ["start", "adjust", "stop", "promote"] as const;
export const rolloutBucketCount = 10000 as const;
