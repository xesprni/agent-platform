/** 自动生成自后端名单字段与预算；运行 pnpm api:generate，禁止手改。 */
export const listContractDefaults = {
  field_name_pattern: "^[A-Za-z_][A-Za-z0-9_]{0,63}$",
  field_types: ["string", "integer", "number", "boolean", "datetime"],
  kinds: ["black", "white"],
  max_field_label_length: 120,
  max_fields: 32,
  max_match_fields: 8,
  max_profile_lists: 100,
  max_text_length: 4096,
} as const;
