/** 草稿只存在当前组件内。用户明确操作后才交给系统剪贴板或下载到本机。 */
import { useState, type ReactElement } from "react";
import { Copy, Download, Check } from "lucide-react";
import { Button, Textarea } from "../../components/ui/controls";
import { company } from "../../components/Brand";
import "./consultation.css";

const topics = [
  "经营周报",
  "多助手协作",
  "知识检索",
  "AI 工具接入",
  "私有部署",
  "版本升级",
];
interface Request {
  topics: string[];
  notes: string;
}
function formatBrief(request: Request): string {
  return [
    company + " · 业务咨询单",
    "希望了解" + (request.topics.join("、") || "智能协作平台"),
    request.notes.trim(),
    "",
    "沟通时请一起确认以下事项",
    "1. 从哪里取数，交付什么报表，多久执行一次？",
    "2. 哪些内容不能发往外部模型，哪些操作需要人工批准？",
    "3. 要接入哪些 AI 工具和制度资料，谁负责授权？",
    "4. 使用哪种应用库，如何备份和演练升级？",
    "5. 谁负责验收，如何核对异常与投递结果？",
  ].join("\n");
}
function download(text: string): void {
  const url = URL.createObjectURL(
    new Blob(["\uFEFF", text], { type: "text/plain;charset=utf-8" }),
  );
  const link = document.createElement("a");
  link.href = url;
  link.download = "健豪业务咨询单.txt";
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 5000);
}
export function Consultation(): ReactElement {
  const [selected, setSelected] = useState<string[]>([]);
  const [notes, setNotes] = useState("");
  const [status, setStatus] = useState("");
  const brief = formatBrief({ topics: selected, notes });
  function toggle(topic: string): void {
    setStatus("");
    setSelected((previous) =>
      previous.includes(topic)
        ? previous.filter((item) => item !== topic)
        : [...previous, topic],
    );
  }
  async function copy(): Promise<void> {
    try {
      await navigator.clipboard.writeText(brief);
      setStatus("已复制咨询单，请自行转交。");
    } catch {
      setStatus("浏览器未允许复制，请下载咨询单。");
    }
  }
  return (
    <section id="contact" className="wrap contact">
      <div>
        <h2>整理你的业务需求</h2>
        <p>
          选择场景，补充希望解决的问题。复制或下载需求清单后，可通过已有渠道转交给
          {company}。
        </p>
        <p>咨询单只在本机生成，不上传、不代发。</p>
      </div>
      <div className="brief">
        <div role="group" aria-label="咨询主题，可多选" className="topics">
          {topics.map((topic) => (
            <Button
              variant="outline"
              key={topic}
              aria-pressed={selected.includes(topic)}
              onClick={() => toggle(topic)}
            >
              {selected.includes(topic) && <Check />}
              {topic}
            </Button>
          ))}
        </div>
        <label htmlFor="brief">补充业务需求（选填，请勿填写敏感信息）</label>
        <Textarea
          id="brief"
          maxLength={800}
          rows={4}
          placeholder="例如，每周一核对三个门店的订单，财务确认后把周报发给管理层。"
          value={notes}
          onChange={(event) => {
            setStatus("");
            setNotes(event.currentTarget.value);
          }}
        />
        <div className="brief-actions">
          <Button
            onClick={() => {
              download(brief);
              setStatus("已请求下载，请在本机核对咨询单。");
            }}
          >
            <Download />
            下载咨询单
          </Button>
          <Button onClick={copy} variant="outline">
            <Copy />
            复制内容
          </Button>
        </div>
        <p role="status">{status}</p>
      </div>
    </section>
  );
}
