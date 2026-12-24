/** 链接和用户码经过 API 白名单校验，禁止接收或回显完整终端输出。 */
import { useEffect, useRef, useState } from "react";
import { cliConstraints } from "../../api/generated/cliConstraints";
import { Copy, ExternalLink } from "lucide-react";
import { Button } from "../../components/ui";
import type { Login, Preset } from "./api";

interface DeviceProps {
  view?: Login;
  cli: Preset["cli"];
}

export function DeviceSteps({ view, cli }: DeviceProps) {
  const expectedUrl = cliConstraints.verificationUrlsByCli[cli];
  const verified = Boolean(
    expectedUrl && expectedUrl === view?.verification_url,
  );
  const [message, setMessage] = useState("");
  const code = verified && view?.phase === "waiting" ? view.user_code : null;
  const generation = useRef<AbortSignal>();
  useEffect(() => {
    // 同一设备码也可能出现在后续登录中，迟到的剪贴板回执只属于原挑战。
    const controller = new AbortController();
    generation.current = controller.signal;
    setMessage("");
    return () => controller.abort();
  }, [view?.login_id, code]);

  async function copy(code: string) {
    const current = generation.current;
    try {
      await navigator.clipboard.writeText(code);
      if (current && !current.aborted) setMessage("设备码已复制");
    } catch {
      if (current && !current.aborted)
        setMessage("无法访问剪贴板，请手动选择设备码复制。");
    }
  }
  return (
    <section aria-label="官方登录步骤" className="cli-steps">
      <ol>
        <li>发起登录，在新窗口打开官方授权页。</li>
        <li>
          核对{" "}
          {expectedUrl && (!view?.verification_url || verified)
            ? new URL(expectedUrl).hostname
            : "官方域名"}{" "}
          后输入本次设备码。请勿分享设备码。
        </li>
        <li>
          返回此窗口等待验证。验证成功后自动保存，仅本人可使用官方账号连接。
        </li>
      </ol>
      {view && (
        <p>
          <span role="status">{view.guidance}</span>
          <span aria-live="off"> · 剩余 {view.remaining_seconds} 秒</span>
        </p>
      )}
      {expectedUrl &&
        verified &&
        code &&
        new RegExp(cliConstraints.codePattern).test(code) && (
          <>
            <a
              className="ui-button ui-button--secondary"
              href={expectedUrl}
              target="_blank"
              rel="noopener noreferrer"
            >
              打开官方授权页 <ExternalLink size={14} aria-hidden="true" />
            </a>
            <div className="cli-code">
              <code>{code}</code>
              <Button
                icon={<Copy size={14} aria-hidden="true" />}
                onClick={() => void copy(code)}
              >
                复制设备码
              </Button>
            </div>
            <span role="status">{message}</span>
          </>
        )}
    </section>
  );
}
