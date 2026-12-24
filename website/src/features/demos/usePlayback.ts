/** 解码和连续绘制交给浏览器。显示时间只按整秒更新，操作进度条时以用户定位为准。 */
import { useEffect, useRef, useState, type RefObject } from "react";

export interface Playback {
  video: RefObject<HTMLVideoElement | null>;
  playing: boolean;
  ready: boolean;
  failed: boolean;
  duration: number;
  seconds: number;
  play: () => void;
  pause: () => void;
  seek: (time: number) => void;
  fail: () => void;
}

/** 只在本页保存各场景的秒数。切换端型或主题会换源，首次拿到新时长时才恢复位置。 */
export function usePlayback(
  sceneId: string,
  progress: RefObject<Map<string, number>>,
): Playback {
  const last = useRef(0);
  const video = useRef<HTMLVideoElement>(null);
  const [playing, setPlaying] = useState(false);
  const [duration, setDuration] = useState(0);
  const [seconds, setSeconds] = useState(0);
  const [failed, setFailed] = useState(false);
  const fail = (): void => setFailed(true);
  useEffect(() => {
    const media = video.current;
    if (!media || failed) return;
    const motion = matchMedia("(prefers-reduced-motion: reduce)");
    let visible = false;
    let auto = !motion.matches;
    let restored = false;
    const positions = progress.current;
    const sync = (): void => {
      const current = Math.floor(media.currentTime);
      if (last.current !== current) {
        last.current = current;
        setSeconds(current);
      }
    };
    const pause = (): void => media.pause();
    const stop = (): void => setPlaying(false);
    const start = (): void => {
      if (!visible || document.hidden) pause();
      else setPlaying(true);
    };
    const visibility = (): void => {
      if (document.hidden) pause();
    };
    const preference = (): void => {
      if (motion.matches) {
        auto = false;
        pause();
      }
    };
    const initialize = (): void => {
      if (!Number.isFinite(media.duration) || media.duration <= 0) {
        fail();
        return;
      }
      if (!restored) {
        restored = true;
        const saved = positions.get(sceneId);
        if (saved !== undefined) {
          media.currentTime = Math.min(media.duration, saved);
          sync();
        }
      }
      setDuration(media.duration);
      if (visible && auto && !document.hidden) {
        auto = false;
        // 浏览器可能拒绝自动播放，保留显式播放入口。
        void media.play().catch(() => undefined);
      }
    };
    const observer = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      if (!visible) pause();
      else if (media.readyState >= HTMLMediaElement.HAVE_METADATA) initialize();
    });
    observer.observe(media);
    media.addEventListener("loadedmetadata", initialize);
    media.addEventListener("timeupdate", sync);
    media.addEventListener("play", start);
    media.addEventListener("pause", stop);
    document.addEventListener("visibilitychange", visibility);
    motion.addEventListener("change", preference);
    if (media.readyState >= HTMLMediaElement.HAVE_METADATA) initialize();
    if (media.error) fail();
    return () => {
      if (restored && !media.error) positions.set(sceneId, media.currentTime);
      observer.disconnect();
      document.removeEventListener("visibilitychange", visibility);
      motion.removeEventListener("change", preference);
      media.removeEventListener("loadedmetadata", initialize);
      media.removeEventListener("timeupdate", sync);
      media.removeEventListener("play", start);
      media.removeEventListener("pause", stop);
      media.pause();
      media.removeAttribute("src");
      media.load();
    };
  }, [failed, sceneId, progress]);
  return {
    video,
    playing,
    failed,
    ready: duration > 0,
    duration,
    seconds,
    fail,
    play: () => {
      void video.current?.play().catch((error) => {
        if (error.name !== "AbortError") fail();
      });
    },
    pause: () => video.current?.pause(),
    seek: (time: number) => {
      const media = video.current;
      if (!media) return;
      media.pause();
      // 读回 currentTime 时浏览器可能仍在异步定位，先按用户目标更新时间。
      const target = Math.min(time, media.duration);
      media.currentTime = target;
      last.current = Math.floor(target);
      setSeconds(last.current);
    },
  };
}
