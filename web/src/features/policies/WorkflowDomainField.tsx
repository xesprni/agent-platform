/** 三个入口共用服务端生成的有限分类，名称按业务方的原始标识展示。 */
import { workflowBusinessDomains } from "../../api/generated/workflowBusinessDomains";
import { Field, Select } from "../../components/ui";

export type WorkflowDomain = (typeof workflowBusinessDomains)[number];
export function parseWorkflowDomain(value: string | null): WorkflowDomain | "" {
  return workflowBusinessDomains.find((domain) => domain === value) ?? "";
}
export function WorkflowDomainField({
  label = "归属业务",
  value,
  onChange,
  filter = false,
  disabled = false,
}: {
  label?: string;
  value: WorkflowDomain | "";
  onChange: (value: WorkflowDomain | "") => void;
  filter?: boolean;
  disabled?: boolean;
}) {
  return (
    <Field label={label}>
      <Select
        name="business_domain"
        value={value}
        required={!filter}
        disabled={disabled}
        onChange={(event) => onChange(parseWorkflowDomain(event.target.value))}
      >
        <option value="" disabled={!filter}>
          {filter ? "全部业务域" : "请选择业务域"}
        </option>
        {workflowBusinessDomains.map((domain) => (
          <option key={domain} value={domain}>
            {domain}
          </option>
        ))}
      </Select>
    </Field>
  );
}
