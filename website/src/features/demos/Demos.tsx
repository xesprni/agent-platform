/** 可交互演示与原始循环动图分开控制，避免动图在后台或减弱动态模式下自动播放。 */
import { useRef, useState, type KeyboardEvent, type ReactElement } from "react";
import {
  Pause,
  Play,
  RotateCcw,
  X,
  ExternalLink,
  Images,
  Download,
} from "lucide-react";
import { Button, Slider } from "../../components/ui/controls";
import { Frame } from "./Frame";
import { Agent } from "./Agent";
import { scenes, type Scene, phase } from "./scenes";
import { usePlayback } from "./usePlayback";
import "./demos.css";

interface SceneProps {
  scene: Scene;
}
function Original({
  scene,
  pause,
}: SceneProps & { pause: () => void }): ReactElement {
  const ref = useRef<HTMLDialogElement>(null);
  const [src, setSrc] = useState("");
  const [failed, setFailed] = useState(false);
  function open(): void {
    pause();
    setFailed(false);
    const mobile = matchMedia("(max-width: 830px)").matches;
    setSrc(`./demos/${scene.id}${mobile ? "-mobile" : ""}.webp`);
    ref.current?.showModal();
  }
  return (
    <>
      <Button
        variant="ghost"
        className="view-webp"
        onClick={open}
        aria-haspopup="dialog"
      >
        <Images size={17} />
        查看动图
      </Button>
      <dialog
        ref={ref}
        onClose={() => setSrc("")}
        aria-labelledby="original-title"
      >
        <div className="dialog-line">
          <strong id="original-title">{scene.short} · 循环动图</strong>
          <Button
            variant="ghost"
            aria-label="关闭动图"
            onClick={() => ref.current?.close()}
          >
            <X />
          </Button>
        </div>
        {src && (
          <img
            src={src}
            alt={scene.steps.join("，")}
            onError={() => setFailed(true)}
          />
        )}
        {failed && <p role="alert">动图未加载，请检查 demos 目录中的文件。</p>}
        <div className="dialog-line">
          <a href={src || undefined} target="_blank" rel="noopener">
            单独打开 <ExternalLink />
          </a>
          <a href={src || undefined} download>
            下载 WebP <Download />
          </a>
        </div>
      </dialog>
    </>
  );
}
function Player({ scene }: SceneProps): ReactElement {
  const { stage, time, playing, pause, toggle, seek, replay } =
    usePlayback(scene);
  const current = phase({ scene, time });
  return (
    <div role="tabpanel" aria-labelledby={scene.id + "-tab"} id="stage">
      <div className="player" ref={stage}>
        <div className="screen">
          <div aria-hidden="true">
            <Frame scene={scene} time={time} />
          </div>
          <div className="controls">
            <Button
              variant="ghost"
              onClick={toggle}
              aria-label={playing ? "暂停演示" : "播放演示"}
            >
              {playing ? (
                <Pause fill="currentColor" />
              ) : (
                <Play fill="currentColor" />
              )}
            </Button>
            <Button variant="ghost" onClick={replay} aria-label="重新播放">
              <RotateCcw />
            </Button>
            <Slider
              min={0}
              max={scene.duration}
              value={time}
              step={0.1}
              aria-label="播放进度"
              aria-valuetext={scene.steps[current]}
              onChange={(event) => seek(event.currentTarget.valueAsNumber)}
              style={{
                backgroundSize: `${(time / scene.duration) * 100}% 3px, 100% 3px`,
              }}
            />
            <span className="timecode">
              00:{String(Math.floor(time)).padStart(2, "0")} / 00:
              {scene.duration}
            </span>
            <Original scene={scene} pause={pause} />
          </div>
        </div>
      </div>
      <div className="summary">
        <h2>{scene.outcome}</h2>
        <p>{scene.condition}</p>
        <p className="sr-only">{scene.steps.join("，")}</p>
      </div>
    </div>
  );
}

export function Demos(): ReactElement {
  const [scene, setScene] = useState(scenes[0]);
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
    <section id="demos" aria-label="应用场景演示">
      <div className="buddies" aria-hidden="true">
        <Agent role="lead" time={0} />
        <Agent role="finance" time={0} />
      </div>
      <div className="switcher" role="tablist" aria-label="选择演示场景">
        {scenes.map((item, index) => (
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
            aria-label={item.title + " · " + item.short}
          >
            <item.icon />
            <span>{item.title}</span>
            <span>{item.short}</span>
          </Button>
        ))}
      </div>
      <Player key={scene.id} scene={scene} />
    </section>
  );
}
