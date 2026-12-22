/** 自动生成自后端 Kafka 消息结构与映射预算；运行 npm run api:generate，禁止手改。 */
export const kafkaInputConstraints = {
  cashierWithdrawRequest: {
    business_id: "/orderId",
    event_time: "/createTime",
    request_id: "/orderId",
    subject_id: "/userId",
  },
  maxDataFields: 128,
  maxDepth: 16,
  maxDiagnostics: 20,
  maxEntries: 100,
  maxFields: 512,
  maxPathLength: 1024,
  maxPreviewBytes: 262144,
  maxSchemaBytes: 65536,
  reservedFields: [
    "business_id",
    "data",
    "event_time",
    "request_id",
    "scenario",
    "subject_id",
  ],
} as const;
