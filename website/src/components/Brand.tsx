/** 共用品牌与导航，手机菜单和主题面板互斥，关闭时恢复键盘焦点。 */
import {
  ArrowUpRight,
  Menu,
  X,
  Monitor,
  Sun,
  Moon,
  Check,
  ChevronDown,
} from "lucide-react";
import { useEffect, useRef, useState, type ReactElement } from "react";
import { Button } from "./ui/controls";
import type { Preference } from "./useTheme";
export const company = "健豪企业咨询有限公司";
export function Brand(): ReactElement {
  return (
    <a className="brand" href="#home">
      <svg viewBox="0 0 40 40" aria-hidden="true" fill="var(--primary)">
        <path d="M2 13 20 3l18 10-8 4.6-10-5.5-10 5.5z" />
        <path d="m2 19 8-4.5V24l6 3.5V17l8-4.5V32l-8 4.5L2 28z" />
        <path d="m28 20 10-5.5v13L28 33z" />
      </svg>
      {company}
    </a>
  );
}
const choices = {
  system: { label: "跟随系统", icon: Monitor },
  light: { label: "浅色", icon: Sun },
  dark: { label: "深色", icon: Moon },
};
const modes: readonly Preference[] = ["system", "light", "dark"];
type Panel = "nav" | "theme" | null;
interface HeaderProps {
  mode: Preference;
  select: (value: Preference) => void;
}
function Links(): ReactElement {
  return (
    <>
      <a href="#demos">业务场景</a>
      <a href="#capabilities">核心能力</a>
      <a href="#security">安全与隐私</a>
      <a href="#updates">持续更新</a>
    </>
  );
}
export function Header({ mode, select }: HeaderProps): ReactElement {
  const [panel, setPanel] = useState<Panel>(null);
  const container = useRef<HTMLElement>(null);
  const menu = useRef<HTMLButtonElement>(null);
  const themeButton = useRef<HTMLButtonElement>(null);
  const Icon = choices[mode].icon;
  useEffect(() => {
    if (!panel) return;
    const outside = (event: PointerEvent): void => {
      if (
        event.target instanceof Node &&
        !container.current?.contains(event.target)
      )
        setPanel(null);
    };
    const screen = matchMedia("(max-width: 860px)");
    const close = (): void => setPanel(null);
    document.addEventListener("pointerdown", outside);
    screen.addEventListener("change", close);
    return () => {
      document.removeEventListener("pointerdown", outside);
      screen.removeEventListener("change", close);
    };
  }, [panel]);
  function dismiss(): void {
    setPanel(null);
    (panel === "nav" ? menu : themeButton).current?.focus();
  }
  return (
    <header
      className="header"
      ref={container}
      onKeyDown={(event) => {
        if (event.key === "Escape" && panel) dismiss();
      }}
      onBlur={(event) => {
        if (
          event.relatedTarget &&
          !event.currentTarget.contains(event.relatedTarget)
        )
          setPanel(null);
      }}
      onClick={(event) => {
        if (event.target instanceof Element && event.target.closest("a"))
          setPanel(null);
      }}
    >
      <div className="wrap">
        <Brand />
        <nav className="desktop-links" aria-label="主导航">
          <Links />
        </nav>
        <div className="theme-switch">
          <Button
            variant="ghost"
            ref={themeButton}
            aria-label={"切换主题，当前" + choices[mode].label}
            aria-expanded={panel === "theme"}
            aria-controls="theme-choices"
            onClick={() => setPanel(panel === "theme" ? null : "theme")}
          >
            <Icon />
            <span>{choices[mode].label}</span>
            <ChevronDown />
          </Button>
          <div
            id="theme-choices"
            hidden={panel !== "theme"}
            role="group"
            aria-label="主题偏好"
          >
            {modes.map((key) => {
              const { label, icon: Option } = choices[key];
              return (
                <Button
                  variant="ghost"
                  key={key}
                  aria-pressed={key === mode}
                  onClick={() => {
                    select(key);
                    dismiss();
                  }}
                >
                  <Option />
                  {label}
                  {mode === key && <Check />}
                </Button>
              );
            })}
          </div>
        </div>
        <a className="button default" href="#contact">
          联系咨询
          <ArrowUpRight />
        </a>
        <Button
          ref={menu}
          variant="ghost"
          className="menu"
          aria-label={panel === "nav" ? "收起导航" : "展开导航"}
          aria-expanded={panel === "nav"}
          aria-controls="links"
          onClick={() => setPanel(panel === "nav" ? null : "nav")}
        >
          {panel === "nav" ? <X /> : <Menu />}
        </Button>
        <nav id="links" hidden={panel !== "nav"} aria-label="移动导航">
          <Links />
        </nav>
      </div>
    </header>
  );
}
