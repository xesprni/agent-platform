/** 展示所选版本的投递契约。旧钱包版本的环境取自该目标的快照。 */
import type { PolicyBundle } from "../../../api/contracts";
import { outputContractDefaults } from "../../../api/generated/outputDefaults";
import type { ResultOutput } from "../../../api/resultOutputContracts";

export function platformSchema(bundle: PolicyBundle, outbox: boolean) {
  const schemas = outputContractDefaults.event_schemas;
  const metadata = outbox ? schemas.kafka_outbox : schemas.delivery;
  const result = bundle.fallback == null ? schemas.original : schemas.fallback;
  return {
    $schema: "https://json-schema.org/draft/2020-12/schema",
    title: `平台结果事件 v${result.properties.schema_version.const}`,
    type: "object",
    properties: { ...result.properties, ...metadata.properties },
    required: [...result.required, ...metadata.required],
    $defs: { ...result.$defs, ...metadata.$defs },
  };
}

export function kafkaMessageMapping(output: ResultOutput) {
  if (output.kafka) return output.kafka;
  const environment = output.wallet_withdraw_v1_environment;
  if (!environment) return undefined;
  const legacy = outputContractDefaults.legacy_wallet_mapping;
  return {
    ...legacy,
    body: {
      ...legacy.body,
      metadata: { ...legacy.body.metadata, environment },
    },
  };
}
