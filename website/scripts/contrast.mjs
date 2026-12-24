/** 从 Chrome 读取实际前景、背景、控件边框与轨道颜色，按 WCAG 相对亮度计算。 */
import assert from "node:assert/strict";
export async function contrast(page) {
  const values = await page.evaluate(() => {
    const root = getComputedStyle(document.documentElement);
    function luminance(input) {
      const hex = input.trim().replace("#", "");
      const rgb = input.startsWith("rgb")
        ? input.match(/\d+/g).slice(0, 3).map(Number)
        : [0, 1, 2].map((i) =>
            parseInt(
              hex.length === 3 ? hex[i].repeat(2) : hex.slice(2 * i, 2 * i + 2),
              16,
            ),
          );
      const [red, green, blue] = rgb.map((component) => {
        const c = component / 255;
        return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
      });
      return red * 0.2126 + green * 0.7152 + blue * 0.0722;
    }
    function ratio(fg, bg) {
      const a = luminance(fg),
        b = luminance(bg);
      return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    }
    const token = (name) => root.getPropertyValue("--" + name).trim();
    function background(el) {
      let node = el;
      while (node) {
        const color = getComputedStyle(node).backgroundColor;
        if (color !== "rgba(0, 0, 0, 0)") return color;
        node = node.parentElement;
      }
      return root.backgroundColor;
    }
    const text = [...document.querySelectorAll("body *")].filter(
      (el) =>
        el.getClientRects().length &&
        [...el.childNodes].some(
          (n) => n.nodeType === Node.TEXT_NODE && n.textContent.trim(),
        ),
    );
    const minText = Math.min(
      ...text.map((el) => ratio(getComputedStyle(el).color, background(el))),
    );
    const input = document.querySelector("textarea");
    return {
      brand: Math.min(
        ...[...document.querySelectorAll(".brand svg")].map((mark) =>
          ratio(getComputedStyle(mark).fill, background(mark)),
        ),
      ),
      body: ratio(root.color, root.backgroundColor),
      muted: ratio(token("muted"), token("wash")),
      emphasis: ratio(token("primary"), token("paper")),
      button: ratio(token("on-primary"), token("primary")),
      hover: ratio(token("on-primary"), token("hover")),
      minText,
      control: ratio(getComputedStyle(input).borderTopColor, background(input)),
      track: ratio(token("track"), token("wash")),
      focus: ratio(token("primary"), token("tint")),
    };
  });
  for (const [key, value] of Object.entries(values)) {
    assert(
      value >= (["control", "track", "focus", "brand"].includes(key) ? 3 : 4.5),
      key + " " + value,
    );
    values[key] = Number(value.toFixed(2));
  }
  return values;
}
