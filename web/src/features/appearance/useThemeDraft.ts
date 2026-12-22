/** 只保存本机改过的字段及其起始值，可合并顶栏或其他标签页对独立字段的修改。 */
import { useEffect, useState } from "react";
import { ThemeDefaults, type ThemePreferences } from "../../theme/preferences";

const fields = ["mode", "palette", "font_size", "density", "layout"] as const;
type Field = (typeof fields)[number];

interface ThemeEdits {
  changes: Partial<ThemePreferences>;
  baseline: ThemePreferences;
}

/** 同一字段有两种不同新值时保留本地输入，等待用户决定采用哪一种。 */
export function useThemeDraft(saved: ThemePreferences) {
  const [edits, setEdits] = useState<ThemeEdits>(() => ({
    baseline: saved,
    changes: {},
  }));
  useEffect(() => {
    // 远端已采用本地选择时，该字段的编辑已结束，后续更新重新跟随已保存值。
    setEdits((current) => {
      const confirmed = fields.filter(
        (key) => current.changes[key] === saved[key],
      );
      if (!confirmed.length) return current;
      const changes = { ...current.changes };
      confirmed.forEach((key) => delete changes[key]);
      return { ...current, changes };
    });
  }, [saved]);
  const draft = { ...saved, ...edits.changes };
  const changed = fields.filter((field) => draft[field] !== saved[field]);
  const conflicts = changed.filter(
    (field) => edits.baseline[field] !== saved[field],
  );

  function update(next: ThemePreferences) {
    const changes: Partial<ThemePreferences> = {};
    const baseline = { ...saved };
    function remember<K extends Field>(key: K) {
      if (next[key] === saved[key]) return;
      changes[key] = next[key];
      if (edits.changes[key] !== undefined && edits.changes[key] !== saved[key])
        baseline[key] = edits.baseline[key];
    }
    fields.forEach(remember);
    setEdits({ baseline, changes });
  }

  function resolve(keepLocal: boolean) {
    const changes = { ...edits.changes };
    if (!keepLocal) conflicts.forEach((field) => delete changes[field]);
    setEdits({ baseline: saved, changes });
  }

  const atDefaults = fields.every(
    (key) => draft[key] === ThemeDefaults.preferences[key],
  );
  return {
    draft,
    dirty: changed.length > 0,
    atDefaults,
    conflicts,
    update,
    resolve,
    clear: () => setEdits({ baseline: saved, changes: {} }),
  };
}
