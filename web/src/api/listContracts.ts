/** 仅保留历史策略绑定的读取契约；名单管理和实时查询已下线。 */
import { z } from "zod";
import { listContractDefaults } from "./generated/listDefaults";

export const listKindSchema = z.enum(listContractDefaults.kinds);
export const listFieldTypeSchema = z.enum(listContractDefaults.field_types);
export const listFieldDefinitionSchema = z.object({
  name: z.string().regex(new RegExp(listContractDefaults.field_name_pattern)),
  label: z.string().min(1).max(listContractDefaults.max_field_label_length),
  type: listFieldTypeSchema,
  required: z.boolean(),
});
const definitionFields = {
  fields: z
    .array(listFieldDefinitionSchema)
    .min(1)
    .max(listContractDefaults.max_fields),
  match_fields: z
    .array(z.string())
    .min(1)
    .max(listContractDefaults.max_match_fields),
};
export const listDefinitionSchema = z.object(definitionFields);
export const policyListBindingSchema = z.object({
  ...definitionFields,
  list_id: z.string().min(1).max(36),
  revision: z.number().int().min(1),
  kind: listKindSchema,
  contract_digest: z.string().regex(/^[0-9a-f]{64}$/),
});
export type ListFieldDefinition = z.infer<typeof listFieldDefinitionSchema>;
export type ListDefinition = z.infer<typeof listDefinitionSchema>;
export type PolicyListBinding = z.infer<typeof policyListBindingSchema>;
