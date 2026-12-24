/** 用户暂停、系统动态偏好和离开视口分别处理，重新出现时不补播后台时间。 */
import { useEffect, useRef, useState, type RefObject } from "react";
import type { Scene } from "./scenes";

interface Playback {
  stage: RefObject<HTMLDivElement | null>;
  time: number;
  playing: boolean;
  toggle: () => void;
  pause: () => void;
  replay: () => void;
  seek: (time: number) => void;
}
const motion = "(prefers-reduced-motion: reduce)";
export function usePlayback(scene: Scene): Playback {
  const stage = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);
  const [playing, setPlaying] = useState(() => !matchMedia(motion).matches);
  const [time, setTime] = useState(() => (playing ? 0 : scene.duration - 1));
  useEffect(() => {
    const preference = matchMedia(motion);
    const changed = (): void => {
      if (preference.matches) setPlaying(false);
    };
    preference.addEventListener("change", changed);
    const observer = new IntersectionObserver(([entry]) =>
      setVisible(entry.isIntersecting),
    );
    if (stage.current) observer.observe(stage.current);
    return () => {
      preference.removeEventListener("change", changed);
      observer.disconnect();
    };
  }, []);
  useEffect(() => {
    if (!visible || !playing) return;
    let last = performance.now();
    let frame: number;
    const animate = (now: number): void => {
      const seconds = Math.min(Math.max(now - last, 0), 100) / 1000;
      last = now;
      setTime((value) => (value + seconds) % scene.duration);
      frame = requestAnimationFrame(animate);
    };
    frame = requestAnimationFrame(animate);
    return () => cancelAnimationFrame(frame);
  }, [visible, playing, scene.duration]);
  return {
    stage,
    time,
    playing,
    toggle: () => setPlaying((value) => !value),
    pause: () => setPlaying(false),
    replay: () => {
      setTime(0);
      setPlaying(true);
    },
    seek: (value) => {
      setTime(value);
      setPlaying(false);
    },
  };
}
