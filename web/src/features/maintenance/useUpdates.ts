/** 使用执行器代号约束确认。重启断连时仅轮询状态，不重试提交。 */
import { useState, useEffect, useRef, useCallback } from "react";
import {
  errorMessage,
  ApiError,
  ResponseContractError,
} from "../../api/client";
import {
  maintenance,
  inProgress,
  type UpdateCheck,
  type UpdateStatus,
} from "./api";
class Polling {
  static readonly milliseconds = 2000;
  static readonly attempts = 900;
}
export function useUpdates() {
  const [status, setStatus] = useState<UpdateStatus>();
  const [checked, setChecked] = useState<UpdateCheck>();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [submitError, setSubmitError] = useState("");
  const [watch, setWatch] = useState(false);
  const active = useRef<AbortController>();
  const polls = useRef(0);
  const submittedGeneration = useRef<string>();
  const read = useCallback(async (check: boolean) => {
    active.current?.abort();
    const request = new AbortController();
    active.current = request;
    setPending(true);
    if (check) {
      setChecked(undefined);
      setSubmitError("");
      submittedGeneration.current = undefined;
      polls.current = 0;
    }
    try {
      const release = check
        ? await maintenance.check(request.signal)
        : undefined;
      const result = release ?? (await maintenance.status(request.signal));
      if (request.signal.aborted) return;
      setError("");
      setStatus(result);
      if (release) setChecked(release);
      if (result.progress) {
        setWatch(inProgress(result.progress));
        if (
          submittedGeneration.current &&
          result.progress.generation !== submittedGeneration.current
        )
          setSubmitError("");
      }
    } catch (cause) {
      if (!request.signal.aborted) setError(errorMessage(cause));
    } finally {
      if (!request.signal.aborted) setPending(false);
    }
  }, []);
  useEffect(() => {
    void read(false);
    return () => active.current?.abort();
  }, [read]);
  useEffect(() => {
    if (!watch || pending) return;
    if (polls.current >= Polling.attempts) {
      setError("等待时间较长，请手动刷新状态核验结果。");
      setWatch(false);
      return;
    }
    const timer = window.setTimeout(() => {
      polls.current++;
      void read(false);
    }, Polling.milliseconds);
    return () => window.clearTimeout(timer);
  }, [watch, pending, read]);
  const apply = async () => {
    if (
      !checked?.progress ||
      !checked.available ||
      status?.progress?.manual_recovery ||
      checked.progress.generation !== status?.progress?.generation ||
      pending ||
      watch
    )
      throw new Error("请重新检查版本和执行器状态。");
    active.current?.abort();
    const request = new AbortController();
    active.current = request;
    setPending(true);
    try {
      const progress = await maintenance.apply(
        {
          generation: checked.progress.generation,
          version: checked.release.version,
          digest: checked.release.image.split("@")[1],
        },
        request.signal,
      );
      if (!request.signal.aborted) {
        setStatus({ ...checked, progress });
        setError("");
        setChecked(undefined);
        polls.current = 0;
        setWatch(inProgress(progress));
      }
    } catch (cause) {
      if (request.signal.aborted) return;
      // 确定拒绝保留原确认内容与提示，只有可能已提交的请求才通过状态核验。
      setSubmitError(errorMessage(cause));
      const unknown =
        (cause instanceof ApiError && cause.status >= 500) ||
        cause instanceof TypeError ||
        cause instanceof ResponseContractError ||
        (cause instanceof DOMException && cause.name === "TimeoutError");
      if (unknown) {
        submittedGeneration.current = checked.progress.generation;
        setChecked(undefined);
        polls.current = 0;
        setWatch(true);
      }
    } finally {
      if (!request.signal.aborted) setPending(false);
    }
  };
  return {
    status,
    checked,
    pending,
    error: error || submitError,
    watch,
    read,
    apply,
  };
}
