import { AuthForm } from "@/components/auth-form";
import { BrandMark } from "@/components/brand-mark";
import { isSupabaseConfigured } from "@/lib/auth";

export default function LoginPage() {
  const configured = isSupabaseConfigured();
  return (
    <main className="flex min-h-screen flex-col items-center justify-center bg-[var(--ground)] px-5 py-12 text-[var(--text)]">
      <div className="w-full max-w-[400px]">
        <div className="mb-6 flex items-center justify-center gap-2.5">
          <BrandMark size="md" />
          <span className="text-lg font-semibold tracking-tight text-[var(--text)]">知见</span>
        </div>
        <section className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-7 sm:p-8">
          {configured ? (
            <AuthForm />
          ) : (
            <>
              <h1 className="text-[22px] font-semibold tracking-tight text-[var(--text)]">欢迎回到知见</h1>
              <p className="mt-1.5 text-sm leading-6 text-[var(--muted)]">
                登录你的私人知识库，随时查阅资料与对话。
              </p>
              <div className="mt-6 rounded-xl border border-[#edd9bd] bg-[#fdf7ef] p-4 text-sm leading-6 text-[var(--warning)]">
                尚未配置 Supabase。请在环境变量中设置项目 URL 和匿名公钥后重新启动前端。
              </div>
            </>
          )}
        </section>
        <p className="mt-6 text-center text-[13px] text-[var(--muted)]">
          独立知识空间 · 原文溯源引用 · 支持本地 Ollama 与<span className="whitespace-nowrap">自定义 API</span>
        </p>
      </div>
    </main>
  );
}
