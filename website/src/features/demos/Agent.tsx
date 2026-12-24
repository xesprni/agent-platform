/** 四位助手用不同的轮廓、配色和标志区分职责。 */
import type { ReactElement } from "react";
export type Role = "lead" | "finance" | "policy" | "writer";
const colors: Record<Role, [string, string, string]> = {
  lead: ["#ffb33c", "#f3601e", "#99300b"],
  finance: ["#46d9c0", "#0b997f", "#075e51"],
  policy: ["#95b0ff", "#5565e5", "#3631a0"],
  writer: ["#d6a5ff", "#9a5de0", "#67289a"],
};
interface AgentProps {
  role: Role;
  time: number;
}
export function Agent({ role, time }: AgentProps): ReactElement {
  const [light, base, shade] = colors[role];
  const blink =
    Math.abs(((time + Object.keys(colors).indexOf(role) * 0.52) % 4) - 2) <
    0.09;
  return (
    <svg className="agent" aria-hidden="true" viewBox="0 0 64 64">
      <path
        fill={shade}
        d="M10 44Q2 24 17 19L48 18Q61 23 54 47Q48 57 32 57Q14 57 10 44"
      />
      <path fill={base} d="M6 35Q6 12 32 12T58 35V39Q58 54 32 54T6 39Z" />
      <path fill={light} d="M8 31Q9 12 32 12T57 30Q36 19 8 31" />
      {role === "lead" && (
        <path fill={base} d="M25 18Q27 4 42 5Q32 10 36 18Z" />
      )}
      {role === "finance" && (
        <path fill={base} d="M9 25L11 7L24 17 M40 17L53 7L55 25" />
      )}
      {role === "policy" && <path fill={shade} d="M11 18L32 7L53 18L32 23Z" />}
      {role === "writer" && <path fill={shade} d="M8 19Q26 0 55 14L45 20Z" />}
      <rect x="12" y="25" width="40" height="24" rx="12" fill="#fffaf3" />
      <g fill={shade}>
        {[24, 40].map((x) => (
          <rect
            key={x}
            x={x - 2.6}
            y={blink ? 36 : 31}
            rx="2.6"
            width="5.2"
            height={blink ? 2 : 9}
          />
        ))}
      </g>
      <path
        d="M29 41Q32 44 35 41"
        fill="none"
        stroke={shade}
        strokeWidth="2"
        strokeLinecap="round"
      />
      <ellipse
        fill="white"
        cx="19"
        cy="21"
        rx="4"
        ry="1.8"
        opacity=".7"
        transform="rotate(-18 19 21)"
      />
    </svg>
  );
}
