/** 外观表单使用各自命名的原生单选组，方向键可依次选择，预设始终带文字。 */
import { useId, type ReactNode } from "react";
import { Check } from "lucide-react";
import { themeOptions } from "../../api/generated/themePreferences";
import { Input } from "../../components/ui";
import { appearancePalettes } from "../../theme/appearanceTokens";
import type {
  Palette,
  ResolvedTheme,
  ThemePreferences,
} from "../../theme/preferences";
import { fieldChoices, fieldLabels, type AppearanceField } from "./options";

interface ThemeOptionsProps {
  value: ThemePreferences;
  mode: ResolvedTheme;
  onChange: (value: ThemePreferences) => void;
  disabled: boolean;
}

interface ThemeChoiceProps {
  name: string;
  value: string;
  checked: boolean;
  onChange: () => void;
  children: ReactNode;
}

function ThemeChoice({ children, ...props }: ThemeChoiceProps) {
  return (
    <label
      className="appearance-choice"
      data-selected={props.checked || undefined}
    >
      <Input type="radio" {...props} />
      {children}
    </label>
  );
}

interface ChoiceFieldProps<K extends AppearanceField> {
  field: K;
  value: ThemePreferences[K];
  onChange: (value: ThemePreferences[K]) => void;
}

function ChoiceField<K extends AppearanceField>({
  field,
  value,
  onChange,
}: ChoiceFieldProps<K>) {
  const name = useId();
  return (
    <fieldset className="appearance-field">
      <legend>{fieldLabels[field]}</legend>
      <div className="appearance-segments">
        {fieldChoices[field].map(
          ({ value: option, label: title, icon: Icon }) => {
            const checked =
              field === "layout" && option === "standard"
                ? value !== "floating"
                : value === option;
            return (
              <ThemeChoice
                key={option}
                name={name}
                value={option}
                checked={checked}
                onChange={() => onChange(option)}
              >
                {Icon && <Icon size={15} aria-hidden="true" />}
                {title}
              </ThemeChoice>
            );
          },
        )}
      </div>
    </fieldset>
  );
}

const paletteGroups = [
  { label: "经典单色", family: "single" },
  { label: "组合配色", family: "multi" },
] as const;

/** 主题色分为单色与组合色；名称和选中标记在色觉差异或强制高对比下仍可识别。 */
function PaletteField({
  value,
  mode,
  onChange,
}: {
  value: Palette;
  mode: ResolvedTheme;
  onChange: (palette: Palette) => void;
}) {
  const name = useId();
  return (
    <fieldset className="appearance-field appearance-palette">
      <legend>主题色</legend>
      {paletteGroups.map((group) => (
        <div className="appearance-family" key={group.label}>
          <p>{group.label}</p>
          <div className="appearance-swatches">
            {themeOptions.palette
              .filter(
                (option) => appearancePalettes[option].family === group.family,
              )
              .map((option) => {
                const { label, swatches } = appearancePalettes[option];
                return (
                  <ThemeChoice
                    key={option}
                    name={name}
                    value={option}
                    checked={value === option}
                    onChange={() => onChange(option)}
                  >
                    <span className="appearance-color-band" aria-hidden="true">
                      {swatches[mode].map((color, index) => (
                        <i key={index} style={{ backgroundColor: color }} />
                      ))}
                    </span>
                    <span className="appearance-color-label">
                      {label}
                      {value === option && (
                        <Check size={14} strokeWidth={2.5} aria-hidden="true" />
                      )}
                    </span>
                  </ThemeChoice>
                );
              })}
          </div>
        </div>
      ))}
    </fieldset>
  );
}

/** 只更新页面草稿，提交和跨设备同步由调用方管理。 */
export function ThemeOptions({
  value,
  mode,
  onChange,
  disabled,
}: ThemeOptionsProps) {
  const set = <K extends keyof ThemePreferences>(
    key: K,
    next: ThemePreferences[K],
  ) => onChange({ ...value, [key]: next });
  return (
    <fieldset
      disabled={disabled}
      className="appearance-settings"
      id="appearance-settings"
      tabIndex={-1}
    >
      <legend className="sr-only">主题设置</legend>
      <PaletteField
        value={value.palette}
        mode={mode}
        onChange={(next) => set("palette", next)}
      />
      <div className="appearance-fields">
        <ChoiceField
          field="mode"
          value={value.mode}
          onChange={(next) => set("mode", next)}
        />
        <ChoiceField
          field="font_size"
          value={value.font_size}
          onChange={(next) => set("font_size", next)}
        />
        <ChoiceField
          field="density"
          value={value.density}
          onChange={(next) => set("density", next)}
        />
        <ChoiceField
          field="layout"
          value={value.layout}
          onChange={(next) => set("layout", next)}
        />
      </div>
    </fieldset>
  );
}
