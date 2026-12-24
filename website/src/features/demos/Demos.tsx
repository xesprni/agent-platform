/** 无录像时展示场景的业务含义、接入条件和待录页面。只为选中的清单项创建播放器。 */
import {
  useState,
  useRef,
  useSyncExternalStore,
  type KeyboardEvent,
  type ReactElement,
} from "react";
import {
  BookOpen,
  ChartColumn,
  ClipboardList,
  Network,
  ShieldCheck,
} from "lucide-react";
import { Button } from "../../components/ui/controls";
import type { Theme } from "../../components/useTheme";
import { scenes, version, mobileQuery, selectClip, type Scene } from "./scenes";
import { Player } from "./Player";
import "./demos.css";

const viewport = matchMedia(mobileQuery);
function subscribe(listener: () => void): () => void {
  viewport.addEventListener("change", listener);
  return () => viewport.removeEventListener("change", listener);
}
function Process({
  scene,
  planned,
}: {
  scene: Scene;
  planned: boolean;
}): ReactElement {
  const pages = [...new Set(scene.steps.map((step) => step.page))];
  return (
    <>
      <div className="process">
        <div className="scenario">
          <span className="scenario-label">{scene.title}</span>
          <h2>{scene.headline}</h2>
          <p>{scene.description}</p>
          <p className="boundary">{scene.boundary}</p>
        </div>
        <ol aria-label="业务流程">
          {scene.steps.map((step, index) => (
            <li key={step.label}>
              <span aria-hidden="true">
                {String(index + 1).padStart(2, "0")}
              </span>
              <strong>{step.label}</strong>
              <p>{step.detail}</p>
            </li>
          ))}
        </ol>
      </div>
      {planned && (
        <div className="recording-plan">
          <ClipboardList aria-hidden="true" />
          <span>计划录制 agent-platform {version} 真实页面</span>
          <span>{pages.join("、")}</span>
        </div>
      )}
    </>
  );
}
const icons = [ChartColumn, Network, BookOpen, ShieldCheck];
export function Demos({ theme }: { theme: Theme }): ReactElement {
  const progress = useRef(new Map<string, number>());
  const [scene, setScene] = useState(scenes[0]);
  const device = useSyncExternalStore(subscribe, () => viewport.matches)
    ? "mobile"
    : "desktop";
  const clip = selectClip(scene, device, theme);
  function navigate(
    event: KeyboardEvent<HTMLButtonElement>,
    index: number,
  ): void {
    const directions: Record<string, number> = {
      Home: 0,
      End: scenes.length - 1,
      ArrowRight: (index + 1) % scenes.length,
      ArrowLeft: (index - 1 + scenes.length) % scenes.length,
    };
    const next = scenes[directions[event.key]];
    if (!next) return;
    event.preventDefault();
    setScene(next);
    document.getElementById(next.id + "-tab")?.focus();
  }
  return (
    <section className="wrap demos" id="demos" aria-label="业务场景">
      <div className="switcher" role="tablist" aria-label="选择业务场景">
        {scenes.map((item, index) => {
          const Icon = icons[index];
          return (
            <Button
              role="tab"
              variant="ghost"
              id={item.id + "-tab"}
              key={item.id}
              aria-selected={scene === item}
              aria-controls="stage"
              tabIndex={scene === item ? 0 : -1}
              onClick={() => setScene(item)}
              onKeyDown={(event) => navigate(event, index)}
              aria-label={device === "mobile" ? item.short : item.title}
            >
              <Icon aria-hidden="true" />
              <span>{item.title}</span>
              <span>{item.short}</span>
            </Button>
          );
        })}
      </div>
      <div
        role="tabpanel"
        aria-labelledby={scene.id + "-tab"}
        id="stage"
        tabIndex={0}
      >
        {clip && (
          <Player
            key={[scene.id, device, theme, clip.src].join("/")}
            scene={scene}
            progress={progress}
            clip={clip}
          />
        )}
        <Process scene={scene} planned={!clip} />
      </div>
    </section>
  );
}
