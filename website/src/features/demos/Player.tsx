/** 仅挂载已声明的真实录屏。媒体出错后卸载全部预览和链接，由用户触发重新加载。 */
import { useEffect, useRef, useState, type ReactElement } from "react";
import {
  Download,
  Expand,
  Play,
  Pause,
  RotateCcw,
  X,
  ExternalLink,
  Film,
} from "lucide-react";
import { Button, Slider } from "../../components/ui/controls";
import type { Recording, Scene } from "./scenes";
import { usePlayback } from "./usePlayback";
import "./player.css";

interface PlayerProps {
  scene: Scene;
  clip: Recording;
}
function clock(seconds: number): string {
  const value = Math.floor(seconds);
  return [Math.floor(value / 60), value % 60]
    .map((n) => String(n).padStart(2, "0"))
    .join(":");
}
interface PreviewProps extends PlayerProps {
  pause: () => void;
  fail: () => void;
}
function Preview({ scene, clip, pause, fail }: PreviewProps): ReactElement {
  const dialog = useRef<HTMLDialogElement>(null);
  const [source, setSource] = useState("");
  useEffect(() => {
    if (!source || source !== clip.src) return;
    const media = dialog.current?.querySelector("video");
    if (!media) return;
    const visibility = (): void => {
      if (document.hidden) media.pause();
    };
    document.addEventListener("visibilitychange", visibility);
    return () => {
      document.removeEventListener("visibilitychange", visibility);
      media.pause();
    };
  }, [source, clip.src]);
  function show(path: string): void {
    pause();
    setSource(path);
    dialog.current?.showModal();
  }
  return (
    <>
      <Button
        variant="ghost"
        aria-haspopup="dialog"
        onClick={() => show(clip.src)}
      >
        <Expand />
        放大查看
      </Button>
      {clip.animation && (
        <Button
          variant="ghost"
          aria-haspopup="dialog"
          onClick={() => {
            if (clip.animation) show(clip.animation);
          }}
        >
          查看动图
        </Button>
      )}
      <a href={clip.src} download>
        <Download />
        下载视频
      </a>
      <dialog
        ref={dialog}
        onClose={() => setSource("")}
        onClick={(event) => {
          if (event.target === event.currentTarget) dialog.current?.close();
        }}
        aria-labelledby="media-heading"
      >
        <div>
          <div className="media-row">
            <strong id="media-heading">{scene.title}</strong>
            <Button
              variant="ghost"
              aria-label="关闭预览"
              onClick={() => dialog.current?.close()}
            >
              <X />
            </Button>
          </div>
          {source && source === clip.src && (
            <video
              src={source}
              muted
              playsInline
              controls
              preload="metadata"
              poster={clip.poster}
              width={clip.width}
              height={clip.height}
              onError={fail}
              aria-label={scene.title}
            />
          )}
          {source && source === clip.animation && (
            <img
              src={source}
              width={clip.width}
              height={clip.height}
              alt={scene.title}
              onError={fail}
            />
          )}
          {source && (
            <div className="media-row">
              <a href={source} target="_blank" rel="noopener noreferrer">
                单独打开 <ExternalLink />
              </a>
              <a href={source} download>
                下载文件 <Download />
              </a>
            </div>
          )}
        </div>
      </dialog>
    </>
  );
}
function Video({
  scene,
  clip,
  retry,
}: PlayerProps & { retry: () => void }): ReactElement {
  const {
    video,
    ready,
    failed,
    duration,
    seconds,
    playing,
    play,
    pause,
    seek,
    fail,
  } = usePlayback();
  const index = Math.max(
    0,
    clip.starts.filter((start) => start <= seconds).length - 1,
  );
  const label = scene.steps[index].label;
  const elapsed = clock(seconds),
    total = clock(duration);
  return (
    <div className="player">
      <div className="media-row">
        <Film />
        <strong>{scene.title}</strong>
        <span>系统实录</span>
      </div>
      <div
        className="screen"
        style={{ aspectRatio: clip.width + "/" + clip.height }}
      >
        {failed ? (
          <div role="alert">
            <p>录屏加载失败，请检查文件或网络连接。</p>
            <Button onClick={retry}>重试</Button>
          </div>
        ) : (
          <>
            <img hidden src={clip.poster} alt="" onError={fail} />
            <video
              ref={video}
              src={clip.src}
              muted
              playsInline
              preload="metadata"
              poster={clip.poster}
              width={clip.width}
              height={clip.height}
              aria-label={scene.title + "录屏"}
              onError={fail}
            />
          </>
        )}
      </div>
      {!failed && (
        <div className="controls">
          <div className="media-row">
            <Button
              variant="ghost"
              aria-label={playing ? "暂停" : "播放"}
              disabled={!ready}
              onClick={playing ? pause : play}
            >
              {playing ? <Pause /> : <Play />}
            </Button>
            <Button
              variant="ghost"
              aria-label="重新播放"
              disabled={!ready}
              onClick={() => {
                seek(0);
                play();
              }}
            >
              <RotateCcw />
            </Button>
            <Slider
              aria-label="播放进度"
              min={0}
              max={Math.ceil(duration) || 1}
              step={1}
              value={seconds}
              disabled={!ready}
              onFocus={pause}
              onPointerDown={pause}
              onChange={(event) => seek(event.currentTarget.valueAsNumber)}
              aria-valuetext={elapsed + " / " + total + "，" + label}
              style={{
                backgroundSize:
                  (duration ? (seconds / duration) * 100 : 0) +
                  "% 4px, 100% 4px",
              }}
            />
            <span>
              {elapsed} / {total}
            </span>
          </div>
          <div className="media-row">
            {ready ? (
              <Preview scene={scene} clip={clip} pause={pause} fail={fail} />
            ) : (
              <span>正在读取录屏…</span>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
export function Player(props: PlayerProps): ReactElement {
  const [attempt, setAttempt] = useState(0);
  return (
    <Video
      {...props}
      key={attempt}
      retry={() => setAttempt((prev) => prev + 1)}
    />
  );
}
