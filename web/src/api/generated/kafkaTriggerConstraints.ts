/** 自动生成自 Kafka 触发器 OpenAPI 约束；运行 npm run api:generate，禁止手改。 */
export const kafkaTriggerConstraints = {
  nameMaxLength: 160,
  topicMaxLength: 200,
  topicPattern: "^[a-zA-Z0-9._-]+$",
  initialPositions: ["LATEST", "EARLIEST"],
} as const;
