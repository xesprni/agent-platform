/** 已保存 Topic 的连接摘要不跳转到数据库管理，不读取或显示凭据正文。 */
import { useCallback } from "react";
import { Loading, MetadataList } from "../../components/ui";
import { useRequest } from "../../hooks/useRequest";
import { triggerApi } from "./api";
export function TopicConnectionSummary({
  subscriptionId,
}: {
  subscriptionId: string;
}) {
  const query = useRequest(
    useCallback(
      (signal: AbortSignal) => triggerApi.topicSource(subscriptionId, signal),
      [subscriptionId],
    ),
  );
  return (
    <>
      <Loading {...query} retry={query.reload} />
      {query.data && (
        <MetadataList
          items={[
            {
              label: "Kafka Broker 地址",
              value: query.data.bootstrap_servers.join(", "),
            },
            { label: "Topic", value: query.data.topic },
            { label: "消费组", value: query.data.consumer_group },
            { label: "安全协议", value: query.data.security_protocol },
            {
              label: "SASL 机制",
              value: query.data.security_protocol.startsWith("SASL")
                ? query.data.sasl_mechanism
                : "不使用",
            },
            {
              label: "认证信息",
              value: query.data.authentication_configured
                ? "已配置（不回显）"
                : "未配置",
            },
          ]}
        />
      )}
      <p className="kafka-trigger-note">
        通过“编辑配置”的 Topic连接信息页修改 Kafka
        地址和认证，无需进入数据库连接管理。
      </p>
    </>
  );
}
