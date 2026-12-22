/** 业务编号筛选显式应用，避免每个按键都发请求；URL 仍是已应用筛选的唯一来源。 */
import { useState } from "react";
import { businessIdError } from "../../api/businessIdentity";
import { BusinessIdField } from "../../components/BusinessIdField";
import { Button } from "../../components/ui";

export function RunBusinessFilter({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  const [draft, setDraft] = useState(value);
  const [attempted, setAttempted] = useState(false);
  const error = draft ? businessIdError(draft) : undefined;
  return (
    <form
      className="run-business-filter list-filters list-filters__inline"
      onSubmit={(event) => {
        event.preventDefault();
        setAttempted(true);
        if (!error) onChange(draft);
      }}
    >
      <BusinessIdField
        value={draft}
        onChange={setDraft}
        required={false}
        error={attempted ? error : undefined}
        help="按完整业务编号精确查询；清空后应用可恢复全部记录。"
      />
      <Button type="submit">查询业务 ID</Button>
    </form>
  );
}
