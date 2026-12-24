/** 首屏与四节实录共享可见区域选择。锚点直接链接到对应章节，名称取自可见文字。 */
import { useRef, type ReactElement } from "react";
import type { Theme } from "../../components/useTheme";
import { DemoImage } from "./DemoImage";
import { scenes, type Scene } from "./scenes";
import { useDevice, usePresentation } from "./usePresentation";
import "./demos.css";

function Steps({ scene }: { scene: Scene }): ReactElement {
  return (
    <div className="process">
      <ol>
        {scene.steps.map((step, index) => (
          <li key={step.label}>
            <span aria-hidden="true">0{index + 1}</span>
            <strong>{step.label}</strong>
            <p>{step.detail}</p>
          </li>
        ))}
      </ol>
      <p className="boundary">{scene.boundary}</p>
    </div>
  );
}

function Access(): ReactElement {
  return (
    <details className="access">
      <summary>查看七款 CLI 的账号、密钥和部署要求</summary>
      <p>
        Codex 和 OpenCode 使用 OpenAI API Key，Claude Code 使用 Anthropic API
        Key，Gemini CLI 使用 Gemini API Key。
      </p>
      <p>
        Qwen Code 使用北京百炼标准密钥，Kimi Code 使用 Moonshot
        中国站开放平台密钥，CodeBuddy 使用中国版独立密钥。会员凭据不能替代 API
        Key。
      </p>
      <p>
        这七款工具中，只有 Codex 和 Kimi Code
        还支持本人官方账号设备码登录。前者须在 ChatGPT
        账号开启设备码授权，后者限获准的编程用途和 kimi-k3
        模型。设备码方式还需单独批准对应镜像。
      </p>
      <p>
        管理员先部署核准镜像，在隔离容器内限制工具权限。升级时从批准清单选择版本，重新验证版本和模型。
      </p>
    </details>
  );
}

export function Demos({ theme }: { theme: Theme }): ReactElement {
  const container = useRef<HTMLDivElement>(null);
  const { active, select } = usePresentation(container);
  const device = useDevice();
  const [main, ...features] = scenes;
  if (!main) throw new Error("缺少工作台实录");
  function illustration(scene: Scene): ReactElement {
    return (
      <DemoImage
        scene={scene}
        recording={scene.recordings[device][theme]}
        active={active === scene.id}
        select={() => select(scene.id)}
      />
    );
  }
  return (
    <div ref={container} className="showcase">
      <section
        className="wrap workspace"
        id={main.id}
        aria-labelledby="workspace-title"
      >
        <h2 id="workspace-title">
          工作台 · {main.title} <span>1.0.1 脱敏实录</span>
        </h2>
        {illustration(main)}
        <p>{main.description}</p>
        <Steps scene={main} />
      </section>
      <nav id="demos" aria-label="特色功能">
        {features.map((scene) => (
          <a key={scene.id} href={"#" + scene.id}>
            {scene.short}
          </a>
        ))}
      </nav>
      {features.map((scene, index) => (
        <section
          key={scene.id}
          className="feature"
          id={scene.id}
          aria-labelledby={scene.id + "-title"}
        >
          <div className="wrap">
            <div className="summary">
              <strong>
                0{index + 1}　{scene.title}
              </strong>
              <h2 id={scene.id + "-title"}>{scene.headline}</h2>
              <p>{scene.description}</p>
            </div>
            {illustration(scene)}
            <Steps scene={scene} />
            {scene.id === "connect" && <Access />}
          </div>
        </section>
      ))}
    </div>
  );
}
