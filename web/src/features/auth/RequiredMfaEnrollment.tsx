/** 受限会话在此绑定本人因子。绑定成功后先保存恢复码，再进入原业务路由。 */
import { useState } from "react";
import { Button } from "../../components/Button";
import { CodeBlock } from "../../components/json";
import { MfaPanel } from "../security/MfaPanel";
import { AuthLayout } from "./AuthLayout";
import { useAuth } from "./AuthProvider";

export function RequiredMfaEnrollment() {
  const auth = useAuth();
  const [, setDirty] = useState(false);
  const codes = auth.recoveryCodes;
  return (
    <AuthLayout
      heading={codes?.length ? "保存恢复码" : "完成第二因素验证"}
      description={
        codes?.length
          ? "验证器已绑定。请离线安全保存以下一次性恢复码。"
          : "绑定验证器后才能进入管理台。当前会话仅可完成本人安全绑定。"
      }
    >
      {codes?.length ? (
        <>
          <p>恢复码仅显示一次。</p>
          <CodeBlock text={codes.join("\n")} language="text" />
          <Button onClick={auth.acknowledgeRecoveryCodes}>
            已安全保存，进入管理台
          </Button>
        </>
      ) : (
        <MfaPanel onDirty={setDirty} />
      )}
      <Button onClick={auth.logout}>退出</Button>
    </AuthLayout>
  );
}
