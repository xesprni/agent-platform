/** 会话恢复后，仅匿名访问需要读取安装状态；保护页原地址留给登录后继续访问。 */
import { useState } from "react";
import { Button } from "../../components/Button";
import { Feedback } from "../../components/feedback";
import { useRequest } from "../../hooks/useRequest";
import { AuthLayout } from "./AuthLayout";
import { LoginPage } from "./LoginPage";
import { SetupForm } from "./SetupForm";
import { readSetupStatus } from "./setupApi";

export function ConsoleEntry() {
  const status = useRequest(readSetupStatus);
  const [login, setLogin] = useState<{ username: string; notice: string }>();
  if (login || status.data?.state === "complete")
    return (
      <LoginPage initialUsername={login?.username} notice={login?.notice} />
    );
  return (
    <AuthLayout
      heading="首次设置"
      description="创建首个管理员账号时，系统会一并准备 Agent 对话所需的数据表。"
    >
      {status.loading ? (
        <p role="status">正在读取系统状态…</p>
      ) : status.error ? (
        <>
          <h2>暂时无法读取系统状态</h2>
          <Feedback placement="inline" error={status.error} />
          <Button onClick={status.reload}>重新检查</Button>
        </>
      ) : status.data?.state === "required" ? (
        <SetupForm
          minimum={status.data.password_min_length}
          onComplete={(username, notice) => setLogin({ username, notice })}
        />
      ) : (
        <>
          <h2>等待管理员初始化</h2>
          <p>当前无法在此创建账号。请联系运维人员，或稍后重新检查。</p>
          <Button onClick={status.reload}>重新检查</Button>
        </>
      )}
    </AuthLayout>
  );
}
