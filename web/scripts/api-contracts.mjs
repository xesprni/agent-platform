/** 离线导出与生成使用同一条流水线；check 模式只比较、不覆写提交的契约。 */
import { spawnSync } from "node:child_process";
import { readFile, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import openapiTS, { astToString } from "openapi-typescript";
import { format } from "prettier";

const webRoot = new URL("../", import.meta.url);
const repositoryRoot = new URL("../", webRoot);
const python =
  process.env.OPENAPI_PYTHON ||
  fileURLToPath(new URL(".venv/bin/python", repositoryRoot));
// schema 不依赖部署设置；子进程不接收 AGENT_PLATFORM_* 秘密或其他运行参数。
const environment = Object.fromEntries(
  Object.entries(process.env).filter(([name]) => !name.startsWith("AGENT_PLATFORM_")),
);
const exported = spawnSync(
  python,
  [fileURLToPath(new URL("export_openapi.py", import.meta.url))],
  {
    cwd: fileURLToPath(repositoryRoot),
    env: environment,
    encoding: "utf8",
    maxBuffer: 10 * 1024 * 1024,
  },
);
if (exported.error || exported.status !== 0) {
  console.error(
    "OpenAPI 导出失败，请先在仓库根目录安装 Python 依赖；也可用 OPENAPI_PYTHON 指定解释器。",
  );
  console.error(exported.error?.message || exported.stderr);
  process.exit(1);
}
const schema = JSON.parse(exported.stdout);
const webVersion = JSON.parse(await readFile(new URL("package.json", webRoot), "utf8")).version;
if (schema.info.version !== webVersion) {
  throw new Error("管理台版本与 API 包版本不一致，请同步 package.json 并执行 uv sync --locked");
}
const resultSources = schema.components.schemas.ResultSource.enum;
if (
  !Array.isArray(resultSources) ||
  !resultSources.length ||
  resultSources.some((value) => typeof value !== "string")
) {
  throw new Error("运行结果来源缺少后端有限枚举契约。");
}
const controlFlowExport = spawnSync(
  python,
  [
    fileURLToPath(new URL("export_openapi.py", import.meta.url)),
    "--control-flow-defaults",
  ],
  {
    cwd: fileURLToPath(repositoryRoot),
    env: environment,
    encoding: "utf8",
    maxBuffer: 1024 * 1024,
  },
);
if (controlFlowExport.error || controlFlowExport.status !== 0) {
  throw new Error("策略节点与分支约束导出失败。");
}
const {
  nodeKinds: policyNodeKinds,
  jdmEditorLimits,
  ...controlFlowDefaults
} = JSON.parse(controlFlowExport.stdout);
const permissionCodes = schema.components.schemas.Permission.enum;
if (
  !Array.isArray(permissionCodes) ||
  !permissionCodes.length ||
  permissionCodes.some((value) => typeof value !== "string")
) {
  throw new Error("账户权限缺少后端有限枚举契约。");
}
function numericLimits(properties, fields) {
  return Object.fromEntries(
    fields.map((name) => {
      const field = properties[name];
      if (
        !field ||
        !Number.isInteger(field.minimum) ||
        !Number.isInteger(field.maximum) ||
        !Number.isInteger(field.default)
      ) {
        throw new Error(`数值配置 ${name} 缺少同源的默认值或边界。`);
      }
      return [
        name,
        {
          minimum: field.minimum,
          maximum: field.maximum,
          default: field.default,
        },
      ];
    }),
  );
}
// 编辑器边界只取协议min/max；新建默认另从AgentConfig创建工厂导出，不能用历史解析默认替代。
function integerField(properties, name) {
  const property = properties?.[name];
  return (
    property?.anyOf?.find((option) => option.type === "integer") ?? property
  );
}
function fieldBounds(properties, name) {
  const field = integerField(properties, name);
  if (!Number.isInteger(field?.minimum) || !Number.isInteger(field?.maximum)) {
    throw new Error(`Agent数值配置 ${name} 缺少同源边界。`);
  }
  return { minimum: field.minimum, maximum: field.maximum };
}
const modelContextWindowMinimum = integerField(
  schema.components.schemas.ModelCapabilityDeclaration.properties,
  "context_window",
)?.minimum;
if (!Number.isInteger(modelContextWindowMinimum)) {
  throw new Error("模型上下文窗口缺少同源最小值。");
}
const agentBudgetLimits = {
  modelMaxTokens: fieldBounds(
    schema.components.schemas.RequestModelSelection.properties,
    "max_tokens",
  ),
  contextTokenBudget: fieldBounds(
    schema.components.schemas.MemoryOptions.properties,
    "context_token_budget",
  ),
  execution: Object.fromEntries(
    [
      "timeout_seconds",
      "max_model_calls",
      "max_tool_calls",
      "max_tokens",
      "max_concurrency",
    ].map((name) => [
      name,
      fieldBounds(
        schema.components.schemas.GovernedExecutionOptions.properties,
        name,
      ),
    ]),
  ),
};
const securityPolicyLimits = numericLimits(
  schema.components.schemas.UpdateSecurityPolicy.properties,
  [
    "access_token_seconds",
    "refresh_token_seconds",
    "session_absolute_seconds",
    "reauth_seconds",
    "password_min_length",
  ],
);
const applicationBudgetLimits = numericLimits(
  schema.components.schemas.ApplicationBudgets.properties,
  Object.keys(schema.components.schemas.ApplicationBudgets.properties),
);
const applicationBudgetDefaults = Object.fromEntries(
  Object.entries(applicationBudgetLimits).map(([name, limit]) => [
    name,
    limit.default,
  ]),
);
const maxBuiltins =
  schema.components.schemas.ScopedToolOptions.properties.builtin.maxItems;
const maxInterrupts =
  schema.components.schemas.GovernedExecutionOptions.properties.interrupt_tools
    .maxItems;
if (!Number.isInteger(maxBuiltins) || maxBuiltins !== maxInterrupts) {
  throw new Error("内置工具与中断设置缺少统一的后端数量约束。");
}
// 与后端类型化工厂同源的运行时默认值；避免UI维护第二份调用额度/提示词。
const defaultsExport = spawnSync(
  python,
  [
    fileURLToPath(new URL("export_openapi.py", import.meta.url)),
    "--agent-defaults",
  ],
  {
    cwd: fileURLToPath(repositoryRoot),
    env: environment,
    encoding: "utf8",
    maxBuffer: 1024 * 1024,
  },
);
if (defaultsExport.error || defaultsExport.status !== 0) {
  console.error("Agent默认配置导出失败，请检查后端类型化默认工厂。");
  process.exit(1);
}
const agentDefaults = JSON.parse(defaultsExport.stdout);
const creationToolsExport = spawnSync(
  python,
  [
    fileURLToPath(new URL("export_openapi.py", import.meta.url)),
    "--agent-creation-tools",
  ],
  {
    cwd: fileURLToPath(repositoryRoot),
    env: environment,
    encoding: "utf8",
    maxBuffer: 1024 * 1024,
  },
);
if (creationToolsExport.error || creationToolsExport.status !== 0) {
  throw new Error("Agent新建工具名称导出失败，请检查后端具名工具常量。");
}
const agentCreationTools = JSON.parse(creationToolsExport.stdout);
if (
  ![agentCreationTools.policy, agentCreationTools.skill].every(
    (name) => typeof name === "string" && name.length,
  )
) {
  throw new Error("Agent新建工具缺少有效名称。");
}
const resourceDefaultsExport = spawnSync(
  python,
  [
    fileURLToPath(new URL("export_openapi.py", import.meta.url)),
    "--resource-defaults",
  ],
  {
    cwd: fileURLToPath(repositoryRoot),
    env: environment,
    encoding: "utf8",
    maxBuffer: 1024 * 1024,
  },
);
if (resourceDefaultsExport.error || resourceDefaultsExport.status !== 0) {
  console.error("资源默认配置导出失败，请检查后端能力声明默认工厂。");
  process.exit(1);
}
const resourceDefaults = JSON.parse(resourceDefaultsExport.stdout);
const outputDefaultsExport = spawnSync(
  python,
  [
    fileURLToPath(new URL("export_openapi.py", import.meta.url)),
    "--output-defaults",
  ],
  {
    cwd: fileURLToPath(repositoryRoot),
    env: environment,
    encoding: "utf8",
    maxBuffer: 1024 * 1024,
  },
);
if (outputDefaultsExport.error || outputDefaultsExport.status !== 0) {
  console.error("输出配置默认值导出失败，请检查后端 ResultOutput 工厂。");
  console.error(outputDefaultsExport.stderr);
  process.exit(1);
}
const outputDefaults = JSON.parse(outputDefaultsExport.stdout);
const listDefaultsExport = spawnSync(
  python,
  [
    fileURLToPath(new URL("export_openapi.py", import.meta.url)),
    "--list-defaults",
  ],
  {
    cwd: fileURLToPath(repositoryRoot),
    env: environment,
    encoding: "utf8",
    maxBuffer: 1024 * 1024,
  },
);
if (listDefaultsExport.error || listDefaultsExport.status !== 0) {
  console.error("名单契约默认值导出失败，请检查后端字段与预算定义。");
  console.error(listDefaultsExport.stderr);
  process.exit(1);
}
const listDefaults = JSON.parse(listDefaultsExport.stdout);
const kafkaInputExport = spawnSync(
  python,
  [
    fileURLToPath(new URL("export_openapi.py", import.meta.url)),
    "--kafka-input-defaults",
  ],
  {
    cwd: fileURLToPath(repositoryRoot),
    env: environment,
    encoding: "utf8",
    maxBuffer: 1024 * 1024,
  },
);
if (kafkaInputExport.error || kafkaInputExport.status !== 0) {
  console.error("Kafka 输入约束导出失败，请检查后端映射契约。");
  console.error(kafkaInputExport.stderr);
  process.exit(1);
}
const kafkaInputConstraints = JSON.parse(kafkaInputExport.stdout);
const businessIdProperty =
  schema.components.schemas.EvaluationCommand.properties.business_id;
if (
  !Number.isInteger(businessIdProperty?.minLength) ||
  !Number.isInteger(businessIdProperty?.maxLength)
) {
  throw new Error("评估业务 ID 缺少后端长度契约，请检查 EvaluationCommand。");
}
const businessIdConstraints = {
  minLength: businessIdProperty.minLength,
  maxLength: businessIdProperty.maxLength,
};
const triggerProperties =
  schema.components.schemas.CreateKafkaTriggerCommand.properties;
const initialPositions = schema.components.schemas.InitialPosition.enum;
if (
  !Number.isInteger(triggerProperties?.name?.maxLength) ||
  !Number.isInteger(triggerProperties?.topic?.maxLength) ||
  typeof triggerProperties?.topic?.pattern !== "string" ||
  !Array.isArray(initialPositions) ||
  !initialPositions.length
) {
  throw new Error("Kafka 触发器缺少同源的名称、Topic 或消费起点约束。");
}
const kafkaTriggerConstraints = {
  nameMaxLength: triggerProperties.name.maxLength,
  topicMaxLength: triggerProperties.topic.maxLength,
  topicPattern: triggerProperties.topic.pattern,
  initialPositions,
};
const llmExport = spawnSync(
  python,
  [
    fileURLToPath(new URL("export_openapi.py", import.meta.url)),
    "--llm-defaults",
  ],
  {
    cwd: fileURLToPath(repositoryRoot),
    env: environment,
    encoding: "utf8",
    maxBuffer: 1024 * 1024,
  },
);
if (llmExport.error || llmExport.status !== 0)
  throw new Error("LLM 默认配置导出失败。");
const { defaults: llmDefaults, properties: llmProperties } = JSON.parse(
  llmExport.stdout,
);
const llmLimits = numericLimits(llmProperties, [
  "request_timeout_seconds",
  "timeout_seconds",
  "max_output_tokens",
  "max_model_calls",
  "max_tool_calls",
  "max_tokens",
]);
const llmTextLimits = Object.fromEntries(
  ["model_ref", "model_id", "system_prompt", "task_template"].map((name) => [
    name,
    llmProperties[name].maxLength,
  ]),
);
const llmMaxSkills = llmProperties.skills.maxItems;
const ast = await openapiTS(schema, {
  alphabetize: true,
  defaultNonNullable: false,
  silent: true,
});
const generated = await format(
  `/** 自动生成自项目 FastAPI OpenAPI；请运行 pnpm api:generate，禁止手工修改。 */\n${astToString(ast)}`,
  { parser: "typescript" },
);
const themeFields = schema.components.schemas.ThemePreferences.properties;
const themeOptions = Object.fromEntries(
  Object.entries(themeFields).map(([name, field]) => [name, field.enum]),
);
const defaultTheme =
  schema.components.schemas.UserThemeView.properties.preferences.default;
const cliInput = schema.components.schemas.CliConnect.properties;
const cliConstraints = {
  ids: schema.components.schemas.CliId.enum,
  modes: schema.components.schemas.AuthMode.enum,
  phases: schema.components.schemas.LoginPhase.enum,
  verificationUrls: schema.components.schemas.VerificationUrl.enum,
  // FastAPI 序列化 OpenAPI 时省略空值，所有非设备预设必须显式生成 null。
  verificationUrlsByCli: Object.fromEntries(
    schema.components.schemas.CliId.enum.map((id) => [
      id,
      schema.components.schemas.CliPreset.properties.verification_url[
        "x-verification-urls-by-cli"
      ][id] ?? null,
    ]),
  ),
  regions: schema.components.schemas.CliPreset.properties.region.enum,
  codePattern: schema.components.schemas.LoginView.properties.user_code.anyOf[0].pattern,
  states: schema.components.schemas.CliState.enum,
  modelPattern: cliInput.model_id.pattern,
  modelLength: cliInput.model_id.maxLength,
  nameLength: cliInput.name.maxLength,
  keyLength: cliInput.api_key.maxLength,
};
const outputs = [
  {
    path: new URL("src/api/generated/cliConstraints.ts", webRoot),
    contents: await format(
      `/** CLI 适配器、状态和接入约束由 OpenAPI 生成，使用 api:generate 更新。 */\nexport const cliConstraints = ${JSON.stringify(cliConstraints)} as const;\n`,
      { parser: "typescript" },
    ),
  },
  {
    path: new URL("src/api/generated/policyTraffic.ts", webRoot),
    contents: await format(
      `/** 灰度动作和基点上限来自发布协议，通过 api:generate 更新。 */\nexport const rolloutActions = ${JSON.stringify(schema.components.schemas.RolloutAction.enum)} as const;\nexport const rolloutBucketCount = ${schema.components.schemas.StartRolloutCommand.properties.basis_points.exclusiveMaximum} as const;\n`,
      { parser: "typescript" },
    ),
  },
  {
    path: new URL("src/api/generated/themePreferences.ts", webRoot),
    contents: await format(
      `/** 从账号主题接口生成的选项与默认值，使用 api:generate 更新。 */\nexport const themeOptions = ${JSON.stringify(themeOptions)} as const;\nexport const defaultThemePreferences = ${JSON.stringify(defaultTheme)} as const;\n`,
      { parser: "typescript" },
    ),
  },
  {
    path: new URL("src/api/generated/llmDefaults.ts", webRoot),
    contents: await format(
      `/** 自动生成自后端 LLM 节点配置；运行 pnpm api:generate，禁止手改。 */\nexport const llmDefaults = ${JSON.stringify(llmDefaults)};\nexport const llmLimits = ${JSON.stringify(llmLimits)} as const;\nexport const llmTextLimits = ${JSON.stringify(llmTextLimits)} as const;\nexport const llmMaxSkills = ${llmMaxSkills};\n`,
      { parser: "typescript" },
    ),
  },
  {
    path: new URL("src/api/generated/controlFlowDefaults.ts", webRoot),
    contents: await format(
      `/** 自动生成自后端策略图与编译预算；运行 pnpm api:generate，禁止手改。 */\nexport const policyNodeKinds = ${JSON.stringify(policyNodeKinds)} as const;\nexport const controlFlowDefaults = ${JSON.stringify(controlFlowDefaults)} as const;\nexport const jdmEditorLimits = ${JSON.stringify(jdmEditorLimits)} as const;\n`,
      { parser: "typescript" },
    ),
  },
  {
    path: new URL("src/api/generated/workflowBusinessDomains.ts", webRoot),
    contents: await format(
      `/** 自动生成自后端 Workflow 业务域；运行 pnpm api:generate，禁止手改。 */\nexport const workflowBusinessDomains = ${JSON.stringify(schema.components.schemas.WorkflowBusinessDomain.enum)} as const;\n`,
      { parser: "typescript" },
    ),
  },
  {
    path: new URL("src/api/generated/resultSources.ts", webRoot),
    contents: await format(
      `/** 自动生成自后端结果来源；运行 pnpm api:generate，禁止手改。 */\nexport const resultSources = ${JSON.stringify(resultSources)} as const;\n`,
      { parser: "typescript" },
    ),
  },
  {
    path: new URL("src/api/generated/kafkaInputConstraints.ts", webRoot),
    contents: await format(
      `/** 自动生成自后端 Kafka 消息结构与映射预算；运行 npm run api:generate，禁止手改。 */\nexport const kafkaInputConstraints = ${JSON.stringify(kafkaInputConstraints)} as const;\n`,
      { parser: "typescript" },
    ),
  },
  {
    path: new URL("src/api/generated/agentCreationTools.ts", webRoot),
    contents: await format(
      `/** 自动生成自后端新建工具名称；运行pnpm api:generate，禁止手改。 */\nexport const agentCreationTools = ${JSON.stringify(agentCreationTools)} as const;\n`,
      { parser: "typescript" },
    ),
  },
  {
    path: new URL("src/api/generated/accessDefaults.ts", webRoot),
    contents: await format(
      `/** 自动生成自后端权限、会话错误码和安全策略约束；运行 pnpm api:generate，禁止手改。 */\nexport const permissionCodes = ${JSON.stringify(permissionCodes)} as const;\nexport const consoleSessionErrors = ${JSON.stringify(schema["x-console-session-errors"])} as const;\nexport const securityPolicyLimits = ${JSON.stringify(securityPolicyLimits)} as const;\n`,
      { parser: "typescript" },
    ),
  },
  {
    path: new URL("src/api/generated/applicationDefaults.ts", webRoot),
    contents: await format(
      `/** 自动生成自后端应用内部预算约束；运行 pnpm api:generate，禁止手改。 */\nexport const applicationBudgetLimits = ${JSON.stringify(applicationBudgetLimits)} as const;\nexport const applicationBudgetDefaults = ${JSON.stringify(applicationBudgetDefaults)} as const;\n`,
      { parser: "typescript" },
    ),
  },
  {
    path: new URL("src/api/generated/kafkaTriggerConstraints.ts", webRoot),
    contents: await format(
      `/** 自动生成自 Kafka 触发器 OpenAPI 约束；运行 npm run api:generate，禁止手改。 */\nexport const kafkaTriggerConstraints = ${JSON.stringify(kafkaTriggerConstraints)} as const;\n`,
      { parser: "typescript" },
    ),
  },
  {
    path: new URL("src/api/generated/agentBudgetLimits.ts", webRoot),
    contents: await format(
      `/** 自动生成自Agent模型、上下文及执行预算OpenAPI边界；运行pnpm api:generate，禁止手改。 */\nexport const agentBudgetLimits = ${JSON.stringify(agentBudgetLimits)} as const;\n`,
      { parser: "typescript" },
    ),
  },
  {
    path: new URL("src/api/generated/agentToolLimits.ts", webRoot),
    contents: await format(
      `/** 自动生成自 Agent 工具的 OpenAPI 数量约束；运行 npm run api:generate，禁止手改。 */\nexport const agentToolLimits = ${JSON.stringify({ maxBuiltins, maxKnowledgeBases: schema.components.schemas.ScopedToolOptions.properties.knowledge_base_ids.maxItems, maxManagedSkills: schema.components.schemas.SkillResourceScope.properties.skill_ids.maxItems })} as const;\n`,
      { parser: "typescript" },
    ),
  },
  {
    path: new URL("src/api/generated/businessIdentity.ts", webRoot),
    contents: await format(
      `/** 自动生成自评估业务 ID 的 OpenAPI 约束；运行 npm run api:generate，禁止手改。 */\nexport const businessIdConstraints = ${JSON.stringify(businessIdConstraints)} as const;\n`,
      { parser: "typescript" },
    ),
  },
  {
    path: new URL("src/api/generated/listDefaults.ts", webRoot),
    contents: await format(
      `/** 自动生成自后端名单字段与预算；运行 pnpm api:generate，禁止手改。 */\nexport const listContractDefaults = ${JSON.stringify(listDefaults)} as const;\n`,
      { parser: "typescript" },
    ),
  },
  {
    path: new URL("src/api/generated/outputDefaults.ts", webRoot),
    contents: await format(
      `/** 自动生成自后端结果输出配置；运行 npm run api:generate，禁止手改。 */\nexport const outputContractDefaults = ${JSON.stringify(outputDefaults)} as const;\n`,
      { parser: "typescript" },
    ),
  },
  { path: new URL("openapi.json", webRoot), contents: exported.stdout },
  {
    path: new URL("src/api/generated/openapi.ts", webRoot),
    contents: generated,
  },
  {
    path: new URL("src/api/generated/agentDefaults.ts", webRoot),
    contents: await format(
      `/** 自动生成自后端AgentConfig默认工厂；运行pnpm api:generate，禁止手改。 */\nimport type { components } from "./openapi";\nexport const agentConfigDefaults: components["schemas"]["AgentConfig"] = ${JSON.stringify(agentDefaults)};\n`,
      { parser: "typescript" },
    ),
  },
  {
    path: new URL("src/api/generated/resourceDefaults.ts", webRoot),
    contents: await format(
      `/** 自动生成自后端模型能力的新输入与历史读取默认工厂；运行pnpm api:generate，禁止手改。 */\nimport type { components } from "./openapi";\ntype ModelCapabilityDefaults = Required<Omit<components["schemas"]["ModelCapabilityDeclaration"], "context_window">> & Pick<components["schemas"]["ModelCapabilityDeclaration"], "context_window">;\nexport const modelContextWindowLimits = ${JSON.stringify({ minimum: modelContextWindowMinimum })};\nexport const modelCapabilityDefaults: ModelCapabilityDefaults = ${JSON.stringify(resourceDefaults.model_capabilities)};\n/** 只补历史读取缺项，不能用于新登记能力声明。 */\nexport const historicalModelCapabilityDefaults: ModelCapabilityDefaults = ${JSON.stringify(resourceDefaults.historical_model_capabilities)};\n`,
      { parser: "typescript" },
    ),
  },
];
if (process.argv.includes("--check")) {
  const drift = [];
  for (const output of outputs) {
    const current = await readFile(output.path, "utf8").catch((error) => {
      if (error.code === "ENOENT") return null;
      throw error;
    });
    if (current !== output.contents) drift.push(fileURLToPath(output.path));
  }
  if (drift.length) {
    console.error(
      `检测到 OpenAPI 契约漂移：\n${drift.join("\n")}\n请运行 pnpm api:generate，检查类型错误并提交 schema 与生成类型。`,
    );
    process.exit(1);
  }
  console.log("OpenAPI 快照与生成类型均与当前后端源码一致（离线检查）。");
} else {
  for (const output of outputs) await writeFile(output.path, output.contents);
  console.log(
    `已从当前后端源码生成 ${Object.keys(schema.paths).length} 条路径的契约。`,
  );
}
