/** 品牌插画以等距投影表达数据、权限与交付之间的关系，不承担产品界面演示。 */
import type { ReactElement } from "react";

function Layer({
  y,
  accent = false,
}: {
  y: number;
  accent?: boolean;
}): ReactElement {
  return (
    <g transform={`translate(300 ${y})`} strokeLinejoin="round">
      <path
        d="M-119 0v16q0 5 7 9L-10 80q10 6 20 0l102-55q7-4 7-9V0"
        fill={accent ? "url(#deep)" : "url(#edge)"}
        stroke="var(--art-line)"
      />
      <path
        d="M-112-8-10-64q10-5 20 0L112-8q14 8 0 16L10 64q-10 5-20 0L-112 8q-14-8 0-16Z"
        fill={accent ? "url(#blue)" : "url(#surface)"}
        stroke="var(--art-line)"
        strokeWidth="1.4"
      />
      <path
        d="M-110 6 -10 61q10 5 20 0L110 6"
        fill="none"
        stroke="var(--shine)"
        opacity=".8"
        strokeWidth="2"
      />
      <path
        d="M-93 31l15 8m5 3 5 3"
        fill="none"
        stroke={accent ? "var(--shine)" : "var(--primary)"}
        strokeLinecap="round"
        strokeWidth="3"
      />
    </g>
  );
}
export function PlatformArt(): ReactElement {
  return (
    <svg
      viewBox="0 0 600 408"
      className="platform-art"
      aria-hidden="true"
      fill="none"
    >
      <defs>
        <linearGradient id="surface" x2=".9" y2=".8">
          <stop stopColor="var(--paper)" />
          <stop offset="1" stopColor="var(--ice)" />
        </linearGradient>
        <linearGradient id="edge">
          <stop stopColor="var(--ice)" />
          <stop offset=".5" stopColor="var(--paper)" />
          <stop offset=".51" stopColor="var(--edge)" />
          <stop offset="1" stopColor="var(--ice)" />
        </linearGradient>
        <linearGradient id="blue" x2=".78" y2=".95">
          <stop stopColor="var(--sky)" />
          <stop offset="1" stopColor="var(--ocean)" />
        </linearGradient>
        <linearGradient id="deep">
          <stop stopColor="var(--ocean)" />
          <stop offset=".5" stopColor="var(--sky)" />
          <stop offset=".51" stopColor="var(--navy)" />
          <stop offset="1" stopColor="var(--ocean)" />
        </linearGradient>
        <pattern id="mesh" width="76" height="42" patternUnits="userSpaceOnUse">
          <path
            d="M0 0 76 42 M0 42 76 0"
            stroke="var(--art-line)"
            strokeWidth=".8"
          />
          <circle cx="38" cy="21" r="2" fill="var(--art-line)" />
        </pattern>
        <radialGradient id="fade">
          <stop offset=".4" stopColor="white" />
          <stop offset="1" stopColor="white" stopOpacity="0" />
        </radialGradient>
        <mask id="mesh-fade">
          <ellipse cx="300" cy="203" rx="310" ry="208" fill="url(#fade)" />
        </mask>
        <filter id="shade" x="-50%" y="-80%" width="200%" height="260%">
          <feGaussianBlur stdDeviation="12" />
        </filter>
        <g id="tile" stroke="var(--art-line)">
          <path
            d="M-72 0v10q0 3 5 6l59 32q8 5 16 0l59-32q5-3 5-6V0"
            fill="url(#edge)"
          />
          <path
            d="M-67-6-8-38q8-5 16 0L67-6q10 6 0 12L8 38q-8 5-16 0L-67 6q-10-6 0-12Z"
            fill="url(#surface)"
          />
        </g>
      </defs>
      <rect
        width="600"
        height="408"
        fill="url(#mesh)"
        mask="url(#mesh-fade)"
        opacity=".47"
      />
      <g stroke="var(--art-line)" strokeWidth="1.6" strokeLinejoin="round">
        <path d="M94 220v-60l91-51 115 64 119-66 89 50v71M94 220v53l100 55 74-41M508 220v53l-100 55-74-41" />
        <path
          d="M71 205 300 331 529 205M135 136l69 38M466 134l-70 39"
          stroke="var(--primary)"
          strokeDasharray="5 5"
        />
        {[
          [185, 109],
          [194, 328],
          [419, 107],
          [408, 328],
          [135, 136],
          [466, 134],
        ].map(([x, y]) => (
          <circle
            key={x}
            cx={x}
            cy={y}
            r="5"
            fill="var(--paper)"
            stroke="var(--primary)"
          />
        ))}
      </g>
      <g filter="url(#shade)" fill="var(--navy)" opacity=".23">
        <path d="m172 281 128-66 128 66-128 70Z" />
        <ellipse cx="94" cy="259" rx="52" ry="21" />
        <ellipse cx="508" cy="259" rx="52" ry="21" />
      </g>
      <Layer y={254} />
      <Layer y={215} accent />
      <Layer y={176} />
      <path
        d="m209 176 91-50 91 50-91 50Z"
        stroke="var(--art-line)"
        strokeDasharray="4 4"
      />
      <g transform="translate(94 220)">
        <use href="#tile" />
        {[-21, -40, -59].map((y) => (
          <g key={y} transform={`translate(0 ${y})`} stroke="var(--art-line)">
            <path d="M-35 0v17a35 14 0 0 0 70 0V0" fill="url(#edge)" />
            <ellipse rx="35" ry="14" fill="url(#surface)" />
            <circle
              cx="22"
              cy="20"
              r="2.5"
              fill="var(--primary)"
              stroke="none"
            />
          </g>
        ))}
        <ellipse cy="-59" rx="25" ry="9" fill="url(#blue)" />
      </g>
      <g transform="translate(508 220)">
        <use href="#tile" />
        <g
          transform="matrix(.92 -.41 0 1 -27 -61)"
          stroke="var(--art-line)"
          strokeWidth="1.5"
        >
          <rect
            x="-10"
            y="-9"
            width="61"
            height="79"
            rx="6"
            fill="url(#edge)"
          />
          <rect width="61" height="79" rx="6" fill="url(#surface)" />
          <path
            d="M12 15H48 M12 24H34"
            stroke="var(--primary)"
            strokeWidth="3"
            strokeLinecap="round"
          />
          <path
            d="M13 63V51h8v12zm14 0V43h8v20zm14 0V33h8v30z"
            stroke="none"
            fill="url(#blue)"
          />
        </g>
      </g>
      <g transform="translate(300 115)">
        <path
          d="M-57-39Q-28-35 2-60l13 5 47 22v42Q60 48 8 79L-5 73Q-56 48-57 5Z"
          fill="url(#deep)"
          stroke="var(--navy)"
        />
        <path
          d="M-46-34Q-19-30 8-55 35-30 62-34V4Q62 47 8 79-46 47-46 4Z"
          fill="url(#blue)"
          stroke="var(--sky)"
          strokeWidth="2"
        />
        <path
          d="M8-43Q30-24 53-24V4Q53 42 8 68-37 42-37 4V-24Q-14-24 8-43Z"
          stroke="var(--shine)"
          opacity=".5"
        />
        <path
          d="M8-52V77Q-44 46-44 4V-31Q-15-29 8-52Z"
          fill="var(--shine)"
          opacity=".11"
        />
        <path
          d="M-15 8 1 24 32-10"
          stroke="var(--shine)"
          strokeWidth="9"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </g>
    </svg>
  );
}
