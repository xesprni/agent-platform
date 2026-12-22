/** 筛选保存在URL；提交与清空均回到第一页，保留页容量和返回来源。 */
import { useSearchParams } from "react-router-dom";
import { useState } from "react";
import {
  WorkflowDomainField,
  parseWorkflowDomain,
} from "./WorkflowDomainField";
import { Button, Field, Input } from "../../components/ui";
export function WorkflowDirectoryFilters() {
  const [search] = useSearchParams();
  return (
    <FilterForm
      key={JSON.stringify([search.get("name"), search.get("business_domain")])}
    />
  );
}
function FilterForm() {
  const [search, setSearch] = useSearchParams();
  const [domain, setDomain] = useState(
    parseWorkflowDomain(search.get("business_domain")),
  );
  return (
    <form
      className="workflow-directory-filters list-filters"
      role="search"
      aria-label="筛选流程"
      onSubmit={(event) => {
        event.preventDefault();
        const fields = new FormData(event.currentTarget);
        const next = new URLSearchParams(search);
        next.delete("business");
        for (const key of ["name", "business_domain"]) {
          const value = String(fields.get(key) ?? "").trim();
          if (value) next.set(key, value);
          else next.delete(key);
        }
        next.delete("page");
        setSearch(next);
      }}
    >
      <Field label="流程名称">
        <Input
          name="name"
          defaultValue={search.get("name") ?? ""}
          maxLength={160}
          placeholder="搜索流程名称"
        />
      </Field>
      <WorkflowDomainField value={domain} onChange={setDomain} filter />
      <Button type="submit" variant="primary">
        搜索
      </Button>
      <Button
        type="button"
        onClick={(event) => {
          const next = new URLSearchParams(search);
          next.delete("name");
          next.delete("business");
          next.delete("business_domain");
          setDomain("");
          event.currentTarget.form?.reset();
          next.delete("page");
          setSearch(next);
        }}
      >
        重置
      </Button>
    </form>
  );
}
