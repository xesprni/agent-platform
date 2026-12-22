/** 登录与首次设置共用品牌区和响应式表单布局。 */
import type { ReactNode } from "react";
import { ShieldCheck } from "lucide-react";
import { ProductBrand } from "../../app/branding";
import { ThemeMenu } from "../../theme/ThemeMenu";

export function AuthLayout({
  heading,
  description,
  children,
}: {
  heading: ReactNode;
  description: ReactNode;
  children: ReactNode;
}) {
  return (
    <main className="login-layout">
      <div className="login-theme-toggle">
        <ThemeMenu />
      </div>
      <section className="login-story">
        <div className="login-brand">
          <ShieldCheck size={28} aria-hidden="true" />
          <span>{ProductBrand.NAME}</span>
        </div>
        <h1>{heading}</h1>
        <p>{description}</p>
      </section>
      <section className="login-form">{children}</section>
    </main>
  );
}
