/** 品牌、导航与贯穿演示舞台的等距曲线。 */
import { ArrowUpRight, Menu, X } from "lucide-react";
import { useRef, useState, type ReactElement } from "react";
import { Button } from "./ui/controls";

export const company = "健豪企业咨询有限公司";
export function Brand(): ReactElement {
  return (
    <a className="brand" href="#home">
      <img src="./mark.svg" width="37" height="37" alt="" />
      {company}
    </a>
  );
}
export function Header(): ReactElement {
  const [open, setOpen] = useState(false);
  const menu = useRef<HTMLButtonElement>(null);
  return (
    <header
      className="header"
      onKeyDown={(event) => {
        if (event.key === "Escape" && open) {
          setOpen(false);
          menu.current?.focus();
        }
      }}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
      onClick={(event) => {
        if (event.target instanceof Element && event.target.closest("a"))
          setOpen(false);
      }}
    >
      <div className="wrap">
        <Brand />
        <Button
          ref={menu}
          variant="ghost"
          className="menu"
          aria-label={open ? "收起导航" : "展开导航"}
          aria-expanded={open}
          aria-controls="links"
          onClick={() => setOpen(!open)}
        >
          {open ? <X /> : <Menu />}
        </Button>
        <nav className={open ? "open" : ""} id="links" aria-label="主导航">
          <a href="#demos">场景演示</a>
          <a href="#capabilities">核心能力</a>
          <a href="#security">安全与隐私</a>
          <a href="#updates">持续更新</a>
        </nav>
        <a className="button default" href="#contact">
          联系咨询
          <ArrowUpRight />
        </a>
      </div>
    </header>
  );
}
export function Flow(): ReactElement {
  return (
    <svg
      className="flow"
      viewBox="0 0 1600 730"
      preserveAspectRatio="none"
      aria-hidden="true"
      fill="none"
    >
      <defs>
        <linearGradient id="ribbon">
          <stop stopColor="#e8a36d" />
          <stop offset=".45" stopColor="#ffe5b4" />
          <stop offset="1" stopColor="#f38c52" />
        </linearGradient>
      </defs>
      {Array.from({ length: 38 }, (_, index) => {
        const n = index / 37;
        return (
          <path
            stroke="url(#ribbon)"
            strokeWidth="1"
            key={index}
            d={`M-70 ${130 + 420 * n} C185 ${100 + 410 * n} 120 ${650 - 410 * n} 560 515 S1250 ${540 + 320 * n} 1350 ${335 - 140 * n} S1550 ${105 + 490 * n} 1700 ${100 + 330 * n}`}
          />
        );
      })}
    </svg>
  );
}
