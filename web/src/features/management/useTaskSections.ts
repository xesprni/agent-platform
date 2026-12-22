/** 章节首次访问才挂载，已访问表单保留；切章节不会丢失草稿。 */
import { useState } from "react";
export function useTaskSections(initial: string) {
  const [tab, setTab] = useState(initial);
  const [visited, setVisited] = useState(new Set([initial]));
  return {
    tab,
    visited,
    select: (next: string) => {
      setTab(next);
      setVisited((current) => new Set([...current, next]));
    },
  };
}
