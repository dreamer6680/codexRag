import { AuthForm } from "@/components/auth-form";
import { BrandMark } from "@/components/brand-mark";
import { isSupabaseConfigured } from "@/lib/auth";

export default function LoginPage() {
  const configured = isSupabaseConfigured();
  return (
    <main className="flex min-h-screen flex-col items-center justify-center bg-[#f2f7f5] px-5 py-12 text-[#162422]">
      <div className="w-full max-w-[400px]">
        <div className="mb-6 flex items-center justify-center gap-2.5">
          <BrandMark size="md" />
          <span className="text-lg font-semibold tracking-tight text-[#162422]">知见</span>
        </div>
        <section className="rounded-2xl border border-[#dfeae6] bg-white p-7 sm:p-8">
          <h1 className="text-[22px] font-semibold tracking-tight text-[#162422]">欢迎回到知见</h1>
          <p className="mt-1.5 text-sm leading-6 text-[#5b6e6a]">
            登录你的私人知识库，随时查阅资料与对话。
          </p>
          <div className="mt-6">
            {configured ? (
              <AuthForm />
            ) : (
              <div className="rounded-xl border border-[#edd9bd] bg-[#fdf7ef] p-4 text-sm leading-6 text-[#9a5b13]">
                尚未配置 Supabase。请在环境变量中设置项目 URL 和匿名公钥后重新启动前端。
              </div>
            )}
          </div>
        </section>
        <p className="mt-6 text-center text-[13px] text-[#5b6e6a]">
          独立知识空间 · 原文溯源引用 · 支持本地 Ollama 与自定义 API
        </p>
      </div>
    </main>
  );
}
