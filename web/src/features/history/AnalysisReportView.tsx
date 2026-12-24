import { useDebugMode, DebugOnly } from "../../components/DebugMode";
/** 展示服务端持久统计，模型文字不能覆盖这里的事实或固定摘要。 */
import { useEffect, useState } from "react";
import { useLocation, useSearchParams } from "react-router-dom";
import { DataTable, JsonView, MetadataList, Tabs } from "../../components/ui";
import { ReportEvidenceList } from "./ReportEvidenceList";
import { ReportQuality } from "./ReportQuality";
import { ReportTiming } from "./ReportTiming";
import {
  formatReportRate,
  type HistoryReport,
  type ReportVersion,
} from "./types";
import "./report.css";

function VersionDescription({ version }: { version: ReportVersion }) {
  return (
    <>
      <p>
        {version.policy_version === null
          ? "未关联发布版本"
          : `策略 v${version.policy_version}`}
        {version.candidate_change_id && (
          <>
            {" "}
            · 候选 <DebugOnly>{version.candidate_change_id}</DebugOnly> r
            {version.candidate_revision}
          </>
        )}
      </p>
      <DebugOnly>
        <code className="report-digest">{version.bundle_digest}</code>
      </DebugOnly>
    </>
  );
}
export function AnalysisReportView({ document }: { document: HistoryReport }) {
  const report = document.statistics;
  const location = useLocation();
  const [search, setSearch] = useSearchParams();
  const [localSection, setLocalSection] = useState("overview");
  const routeReport = location.pathname.startsWith("/history/reports/");
  const { enabled } = useDebugMode();
  const sections = [
    { value: "overview", label: "范围与版本" },
    { value: "behavior", label: "行为变化" },
    { value: "quality", label: "数据质量" },
    { value: "timing", label: "耗时口径" },
    { value: "evidence", label: "样本与证据" },
    ...(enabled ? [{ value: "raw", label: "完整原文" }] : []),
  ];
  const requested = routeReport
    ? (search.get("section") ?? "overview")
    : localSection;
  const section = sections.some((item) => item.value === requested)
    ? requested
    : "overview";
  const [evidenceVisited, setEvidenceVisited] = useState(
    section === "evidence",
  );
  useEffect(() => {
    if (section === "evidence") setEvidenceVisited(true);
  }, [section]);
  return (
    <article className="analysis-report" aria-label="确定性分析报告">
      <header>
        <h2>确定性分析报告</h2>
        <p>由固定运行证据计算，仅描述这组明确样本，不代表总体随机抽样。</p>
      </header>
      <Tabs
        label="分析报告章节"
        value={section}
        items={sections}
        onChange={(next) => {
          if (routeReport) {
            const params = new URLSearchParams(search);
            if (next === "overview") params.delete("section");
            else params.set("section", next);
            setSearch(params);
          } else setLocalSection(next);
        }}
      />
      <div className="analysis-report__content">
        <div hidden={section !== "overview"}>
          <MetadataList
            items={[
              { label: "报告", value: document.id },
              { label: "生成时间", value: document.created_at },
              { label: "策略", value: report.selection.policy_id },
              {
                label: "样本选择",
                value: `明确指定的 ${report.sample_count} 个${report.selection.kind === "RULE" ? "规则运行" : "模拟运行"}`,
              },
              {
                label: "范围",
                value: `${report.selection.window.start} 至 ${report.selection.window.end}`,
              },
              {
                label: "时间口径",
                value: "源运行创建时间（UTC）；包含开始，不包含结束",
              },
              {
                label: "比较方式",
                value:
                  report.comparison_mode === "CANDIDATE"
                    ? "固定候选对照"
                    : "各自原版本复核",
              },
              {
                label: "报告摘要",
                value: (
                  <code className="report-digest">
                    {document.report_digest}
                  </code>
                ),
              },
            ]}
          />
          <section>
            <h3>固定版本</h3>
            <p>
              基线共 {report.baselines.length}{" "}
              个固定版本，不使用当前正式版本替换历史事实。
            </p>
            <ul>
              {report.baselines.map((version, index) => (
                <li key={`${version.bundle_digest}:${index}`}>
                  <VersionDescription version={version} />
                </li>
              ))}
            </ul>
            {report.candidate ? (
              <>
                <h4>本次候选</h4>
                <VersionDescription version={report.candidate} />
              </>
            ) : (
              <p>未指定新候选；每个样本按原始策略包复核。</p>
            )}
          </section>
        </div>
        <section hidden={section !== "behavior"}>
          <h3>行为变化</h3>
          <p>仅两侧成功且有真实结果的样本可比较；未知样本保留在总样本中。</p>
          <DataTable label="行为变化与运行失败率">
            <thead>
              <tr>
                <th>指标</th>
                <th>分子 / 分母及比例</th>
                <th>未知样本</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <th scope="row">整体结果变化</th>
                <td>{formatReportRate(report.result_change)}</td>
                <td>{report.result_unknown}</td>
              </tr>
              {report.decision_change && (
                <tr>
                  <th scope="row">决策字段变化</th>
                  <td>{formatReportRate(report.decision_change)}</td>
                  <td>{report.decision_unknown}</td>
                </tr>
              )}
              <tr>
                <th scope="row">基线运行失败 / 超时</th>
                <td>{formatReportRate(report.baseline.failure_rate)}</td>
                <td>按所有样本计数</td>
              </tr>
              <tr>
                <th scope="row">回放运行失败 / 超时</th>
                <td>{formatReportRate(report.replay.failure_rate)}</td>
                <td>按所有样本计数</td>
              </tr>
            </tbody>
          </DataTable>
          <p>
            {report.decision_path
              ? `决策字段路径：${report.decision_path.join(".")}。缺键为未知，真实 null 保留为可比较值。`
              : "未指定决策字段；整体 JSON 变化不等于策略决策变化。"}
          </p>
          <p className="report-limitation">
            没有已核实的真实标签，准确率与收益均不可计算。结论范围：
            {report.conclusion}。
          </p>
        </section>
        <div hidden={section !== "quality"}>
          <ReportQuality report={report} />
        </div>
        <div hidden={section !== "timing"}>
          <ReportTiming report={report} />
        </div>
        <div hidden={section !== "evidence"}>
          {(evidenceVisited || section === "evidence") && (
            <ReportEvidenceList
              key={document.id}
              evidence={report.evidence}
              decision={report.decision_path !== null}
            />
          )}
        </div>
        {section === "raw" && (
          <section aria-label="完整确定性报告原文">
            <JsonView value={document} />
          </section>
        )}
      </div>
    </article>
  );
}
