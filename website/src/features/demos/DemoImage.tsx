/** 真实界面只通过当前组合的图片展示。主图和预览分别持有选择、加载结果与重试次数。 */
import { useRef, useState, type ReactElement } from "react";
import { Expand, ExternalLink, Pause, Play, X } from "lucide-react";
import { Button } from "../../components/ui/controls";
import { sourceOf, type Recording, type Scene } from "./scenes";
import { useMotion, useVisiblePage } from "./usePresentation";

interface DemoProps {
  recording: Recording;
  scene: Scene;
}
interface FrameProps extends DemoProps {
  src: string;
  preview?: boolean;
}

/** 由父级用完整地址作为 key。旧节点的事件只能影响旧实例，重试也使用新节点。 */
function Frame({ recording, scene, src, preview }: FrameProps): ReactElement {
  const [attempt, setAttempt] = useState(0);
  const [status, setStatus] = useState<"loading" | "ready" | "failed">(
    "loading",
  );
  if (status === "failed")
    return (
      <div role="alert">
        <p>{preview ? "预览" : "演示"}加载失败，请检查文件或网络连接。</p>
        <Button
          variant="outline"
          onClick={() => {
            setAttempt((value) => value + 1);
            setStatus("loading");
          }}
        >
          {preview ? "重试预览" : "重试"}
        </Button>
      </div>
    );
  return (
    <img
      key={attempt}
      className={status}
      src={src}
      width={recording.width}
      height={recording.height}
      alt={scene.title + "实录，" + scene.headline}
      decoding="async"
      loading={
        preview || scene.id === "report" || src === sourceOf(recording, true)
          ? "eager"
          : "lazy"
      }
      fetchPriority={scene.id === "report" ? "high" : "auto"}
      onLoad={() => setStatus("ready")}
      onError={() => setStatus("failed")}
    />
  );
}

function ImageActions({
  animate,
  toggle,
  src,
}: {
  animate: boolean;
  toggle: () => void;
  src: string;
}): ReactElement {
  return (
    <>
      <Button variant="ghost" onClick={toggle}>
        {animate ? <Pause /> : <Play />}
        {animate ? "暂停为静帧" : "播放动图"}
      </Button>
      <a href={src} target="_blank" rel="noopener noreferrer">
        <ExternalLink />
        查看原图
      </a>
    </>
  );
}

/** 弹窗初始沿用主图选择，之后独立切换。关闭即卸载，重开不保留上次错误。 */
function Preview({
  initial,
  ...props
}: DemoProps & { initial: boolean }): ReactElement {
  const [animate, toggle] = useMotion(initial);
  const visible = useVisiblePage();
  const src = sourceOf(props.recording, animate);
  return (
    <>
      <div className="demo-actions">
        <ImageActions animate={animate} toggle={toggle} src={src} />
        <a href={src} download>
          下载原图
        </a>
      </div>
      <div
        className="preview-image"
        role="region"
        aria-label="放大界面"
        tabIndex={0}
      >
        {visible && <Frame key={src} {...props} src={src} preview />}
      </div>
    </>
  );
}

interface IllustrationProps extends DemoProps {
  active: boolean;
  select: () => void;
}
export function DemoImage({
  active,
  select,
  ...props
}: IllustrationProps): ReactElement {
  const dialog = useRef<HTMLDialogElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const [enabled, toggleMotion] = useMotion();
  const animate = active && enabled;
  function toggle(): void {
    select();
    if (animate || !enabled) toggleMotion();
  }
  const { recording, scene } = props;
  const src = sourceOf(recording, animate);
  return (
    <div className="illustration">
      <div className="demo-actions">
        <ImageActions animate={animate} toggle={toggle} src={src} />
        <Button
          ref={trigger}
          variant="ghost"
          aria-haspopup="dialog"
          onClick={() => {
            if (!dialog.current || dialog.current.open) return;
            select();
            dialog.current.showModal();
            setOpen(true);
          }}
        >
          <Expand />
          放大预览
        </Button>
      </div>
      <div
        data-demo={scene.id}
        className="demo-image"
        style={{ aspectRatio: recording.width + " / " + recording.height }}
      >
        <Frame key={src} {...props} src={src} />
      </div>
      <dialog
        ref={dialog}
        aria-labelledby={scene.id + "-preview"}
        onClose={(event) => {
          // 原生关闭事件异步送达，快速重开时不能清空新预览或夺走焦点。
          if (event.currentTarget.open) return;
          setOpen(false);
          trigger.current?.focus({ preventScroll: true });
        }}
        onClick={(event) => {
          if (event.target === event.currentTarget) event.currentTarget.close();
        }}
      >
        <div className="preview-content">
          <div className="preview-heading">
            <strong id={scene.id + "-preview"}>{scene.title}</strong>
            <Button variant="ghost" onClick={() => dialog.current?.close()}>
              <X />
              关闭预览
            </Button>
          </div>
          {open && <Preview {...props} initial={animate} />}
        </div>
      </dialog>
    </div>
  );
}
