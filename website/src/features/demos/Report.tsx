/** 周报由同一组合成订单计算总额和同比较值，避免图表与摘要口径不一致。 */
import type { ReactElement } from "react";
import {
  ArrowUpRight,
  CheckCheck,
  CalendarDays,
  MousePointer2,
  FileCheck2,
  Send,
} from "lucide-react";
import { Agent } from "./Agent";
import { completion, phase, ease, progress, type FrameProps } from "./scenes";

const thisWeek = [3.2, 4.5, 4.2, 2.6, 4.8, 4.34, 5];
const lastWeek = [2.8, 3.55, 3.8, 3.25, 4.15, 3.65, 4.2];
const days = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
const total = (values: number[]): number =>
  values.reduce((sum, value) => sum + value, 0);
const amount = Math.round(total(thisWeek) * 10000);
const growth = (100 * (total(thisWeek) / total(lastWeek) - 1)).toFixed(1);
const change = Math.round(100 * (thisWeek[3] / lastWeek[3] - 1));
const orders = 1280;
const messages = [
  "周一 09:00 · 读取上周门店订单",
  "周四销售额较前一周同期下降 20%",
  "经营周报已生成，附有门店明细",
  "请确认周报和接收人",
  "财务负责人已确认，正在推送",
];

function curve(values: number[]): string {
  return values
    .map((value, index) => {
      const y = (6 - value) * 40;
      const x = index * 100;
      if (index === 0) return "M0 " + y;
      return `C${x - 60} ${(6 - values[index - 1]) * 40},${x - 40} ${y},${x} ${y}`;
    })
    .join(" ");
}
function Chart({ time }: { time: number }): ReactElement {
  const trace = ease(progress(time, 0, 2.6));
  const analysis = ease(progress(time, 2.5, 0.5));
  return (
    <div className="chart">
      <div className="legend">
        <b>销售趋势</b>
        <small>万元</small>
        <span>上周</span>
        <span>前一周</span>
      </div>
      <div className="graph">
        {[6, 5, 4, 3, 2].map((val, index) => (
          <div key={val} className="gridline" style={{ top: index * 25 + "%" }}>
            <span>{val}</span>
          </div>
        ))}
        <svg
          viewBox="0 0 600 160"
          preserveAspectRatio="none"
          overflow="visible"
        >
          <defs>
            <linearGradient id="apricot" x2="0" y2="1">
              <stop stopColor="#ff8635" stopOpacity=".38" />
              <stop offset="1" stopColor="#ffcd83" stopOpacity=".06" />
            </linearGradient>
          </defs>
          <path
            d={curve(lastWeek)}
            stroke="#969fb2"
            strokeDasharray="5 6"
            fill="none"
            strokeWidth="2.2"
          />
          <g
            style={{ clipPath: `inset(-4% ${(1 - trace) * 100 - 0.5}% 0 -2%)` }}
          >
            <path d={curve(thisWeek) + " L600 160H0Z"} fill="url(#apricot)" />
            <path
              d={curve(thisWeek)}
              stroke="#ee641c"
              strokeWidth="3.6"
              fill="none"
            />
          </g>
        </svg>
        {days.map((day, index) => (
          <div
            key={day}
            className="point"
            style={{ left: (index / 6) * 100 + "%" }}
          >
            <i
              style={{
                top: (6 - thisWeek[index]) * 25 + "%",
                opacity: trace >= index / 6 ? 1 : 0,
              }}
            />
            <span>{day}</span>
          </div>
        ))}
        <div
          className="dip"
          style={{
            opacity: analysis,
            transform: `translate(-50%, ${(1 - analysis) * 10}px)`,
          }}
        >
          周四 {change}%
        </div>
      </div>
    </div>
  );
}

export function Report(props: FrameProps): ReactElement {
  const { time, scene } = props;
  const [, analysis, , approval, delivery] = scene.starts;
  const portion = 0.22 + 0.78 * ease(progress(time, 0, analysis));
  const approved = time >= delivery;
  const sent = time >= completion(scene);
  const action = time >= approval && !approved;
  return (
    <div className="detail">
      <div className="doc-title">
        <h3>门店经营周报</h3>
        <small>
          <CalendarDays />
          06.08 – 06.14
        </small>
      </div>
      <div className="metrics">
        <div>
          <small>销售总额</small>
          <b>¥{Math.round(amount * portion).toLocaleString("en-US")}</b>
        </div>
        <div>
          <small>订单量</small>
          <b>{Math.round(orders * portion).toLocaleString("en-US")}</b>
        </div>
        <div>
          <small>销售额周环比</small>
          <b className="increase">
            {time < analysis ? "计算中" : `+${growth}%`}
            {time >= analysis && <ArrowUpRight />}
          </b>
        </div>
      </div>
      <Chart time={time} />
      <div className={`notice ${sent ? "success" : ""}`}>
        <Agent role="finance" time={time} />
        <div>
          <strong>财务助手</strong>
          <span>{sent ? "已推送至管理层工作群" : messages[phase(props)]}</span>
        </div>
        {action && (
          <div
            className="sim-button"
            style={{
              transform: `scale(${1 - 0.06 * Math.sin(Math.PI * progress(time, delivery - 0.3, 0.3))})`,
            }}
          >
            <Send />
            确认发送
            <MousePointer2
              fill="#28201a"
              className="cursor"
              style={{
                opacity: progress(time, delivery - 1.5, 0.4),
                transform: `translate(${(1 - ease(progress(time, delivery - 1.5, 1.2))) * -112}%, ${(1 - ease(progress(time, delivery - 1.5, 1.2))) * -80}%)`,
              }}
            />
          </div>
        )}
        {approved && (
          <small className="approved">
            {sent ? <CheckCheck /> : <FileCheck2 />}
            {sent ? "已送达" : "已确认"}
          </small>
        )}
      </div>
    </div>
  );
}
