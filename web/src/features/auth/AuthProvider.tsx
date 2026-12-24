/** 身份与固定期限会话只在内存保存；权限来自实时服务端，角色名不授予通配能力。 */
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { z } from "zod";
import { useDebugMode } from "../../components/DebugMode";
import type { LoginRequest, VerifyMfaRequest } from "./requests";
import { api, errorMessage } from "../../api/client";
import { type User } from "../../api/contracts";
import {
  loginResultSchema,
  completeSchema,
  type LoginChallenge,
  type LoginComplete,
  type FactorInput,
} from "./contracts";
import {
  acceptSession,
  authRequest,
  onSessionNotice,
  refreshSession,
  resetSession,
  announceSessionChange,
} from "./session";
interface AuthContextValue {
  user: User | null;
  loading: boolean;
  error: string;
  challenge: LoginChallenge | null;
  sessionExpiresAt: string | null;
  login: (username: string, password: string) => Promise<void>;
  verifyMfa: (factor: FactorInput) => Promise<void>;
  cancelChallenge: () => void;
  logout: () => void;
  invalidate: (message: string) => void;
  adopt: (value: LoginComplete) => void;
  can: (permission: string) => boolean;
  recoveryCodes?: string[] | null;
  acknowledgeRecoveryCodes?: () => void;
}
class SessionTiming {
  static readonly refreshLeadMs = 30000;
}
const AuthContext = createContext<AuthContextValue | null>(null);
export function AuthProvider({ children }: { children: ReactNode }) {
  const { bindAccount } = useDebugMode();
  const [session, setSession] = useState<LoginComplete | null>(null);
  const [challenge, setChallenge] = useState<LoginChallenge | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [recoveryCodes, setRecoveryCodes] = useState<string[] | null>(null);
  const generation = useRef(0);
  const logoutBusy = useRef(false);
  // 续期仍替换令牌与定时器。只在校验后的完整用户视图（含角色、权限）相等时复用引用。
  const renew = useCallback(
    (value: LoginComplete) => {
      bindAccount(JSON.stringify([value.user.tenant_id, value.user.id]));
      setSession((previous) =>
        previous && JSON.stringify(previous.user) === JSON.stringify(value.user)
          ? { ...value, user: previous.user }
          : value,
      );
    },
    [bindAccount],
  );
  const clear = useCallback(() => {
    generation.current += 1;
    resetSession();
    bindAccount(null);
    setSession(null);
    setRecoveryCodes(null);
    setChallenge(null);
  }, [bindAccount]);
  const adopt = useCallback(
    (value: LoginComplete) => {
      generation.current += 1;
      announceSessionChange();
      bindAccount(JSON.stringify([value.user.tenant_id, value.user.id]));
      acceptSession(value);
      setSession(value);
      setRecoveryCodes(value.recovery_codes ?? null);
      setChallenge(null);
      setError("");
    },
    [bindAccount],
  );
  useEffect(() => {
    let active = true;
    api.setToken(null);
    const current = generation.current;
    api.setRefreshHandler(async () => {
      const value = await refreshSession();
      if (active) renew(value);
    });
    void refreshSession()
      .then((value) => {
        if (active && current === generation.current) renew(value);
      })
      .catch(() => {
        // 只清除本次冷启动的偏好，过期回执不能清除后续登录的身份。
        if (active && current === generation.current) bindAccount(null);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    const unlisten = onSessionNotice(clear);
    window.addEventListener("auth-expired", clear);
    return () => {
      active = false;
      unlisten();
      window.removeEventListener("auth-expired", clear);
      api.setRefreshHandler();
    };
  }, [bindAccount, clear, renew]);
  useEffect(() => {
    if (!session) return;
    const current = generation.current;
    const absolute = new Date(session.session_expires_at).getTime();
    const remaining = Math.min(
      session.expires_in * 1000,
      absolute - Date.now(),
    );
    // 最后30秒直接等待固定截止，避免短剩余期反复刷新产生请求风暴。
    const delay =
      remaining > SessionTiming.refreshLeadMs
        ? remaining - SessionTiming.refreshLeadMs
        : remaining;
    const timer = setTimeout(
      () => {
        if (Date.now() >= absolute) {
          clear();
          return;
        }
        void refreshSession()
          .then((value) => {
            if (current === generation.current) renew(value);
          })
          .catch((cause) => {
            if (current === generation.current) {
              setError(errorMessage(cause));
              clear();
            }
          });
      },
      Math.max(0, delay),
    );
    return () => clearTimeout(timer);
  }, [session, clear, renew]);
  const login = useCallback(
    async (username: string, password: string) => {
      bindAccount(null);
      resetSession();
      const current = ++generation.current;
      const value = await authRequest(
        "/auth/login",
        loginResultSchema,
        { username, password } satisfies LoginRequest,
        "POST",
        { anonymous: true },
      );
      if (current !== generation.current) return;
      if ("next_step" in value) setChallenge(value);
      else adopt(value);
    },
    [adopt, bindAccount],
  );
  const verifyMfa = useCallback(
    async (factor: FactorInput) => {
      if (!challenge) return;
      const current = generation.current;
      const value = await authRequest(
        "/auth/mfa/verify",
        completeSchema,
        {
          challenge_token: challenge.challenge_token,
          ...factor,
        } satisfies VerifyMfaRequest,
        "POST",
        { anonymous: true },
      );
      if (current === generation.current) adopt(value);
    },
    [adopt, challenge],
  );
  const logout = useCallback(() => {
    if (logoutBusy.current) return;
    logoutBusy.current = true;
    setError("");
    const current = generation.current;
    // 清理界面前保留Bearer和CSRF完成撤销；失败不伪装已服务端退出。
    void authRequest("/auth/logout", z.null())
      .then(() => {
        if (current !== generation.current) return;
        resetSession(true);
        clear();
      })
      .catch((cause) => {
        if (current === generation.current) setError(errorMessage(cause));
      })
      .finally(() => {
        logoutBusy.current = false;
      });
  }, [clear]);
  const user = session?.user ?? null;
  const sessionExpiresAt = session?.session_expires_at ?? null;
  const can = useCallback(
    (permission: string) => Boolean(user?.permissions.includes(permission)),
    [user],
  );
  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      recoveryCodes,
      acknowledgeRecoveryCodes: () => setRecoveryCodes(null),
      loading,
      error,
      challenge,
      sessionExpiresAt,
      login,
      verifyMfa,
      cancelChallenge: () => {
        generation.current += 1;
        setChallenge(null);
      },
      logout,
      invalidate: (message) => {
        clear();
        setError(message);
      },
      adopt,
      can,
    }),
    [
      user,
      sessionExpiresAt,
      recoveryCodes,
      loading,
      error,
      challenge,
      login,
      verifyMfa,
      logout,
      clear,
      adopt,
      can,
    ],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
export function useAuth(): AuthContextValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error("身份上下文未初始化");
  return value;
}
