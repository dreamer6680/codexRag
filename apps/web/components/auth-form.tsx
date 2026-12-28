"use client";

import { useActionState, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { signIn, signUp, type AuthState } from "@/app/login/actions";

const initialState: AuthState = {};

export function AuthForm() {
  const [mode, setMode] = useState<"sign-in" | "sign-up">("sign-in");
  const [signInState, signInAction, signInPending] = useActionState(signIn, initialState);
  const [signUpState, signUpAction, signUpPending] = useActionState(signUp, initialState);
  const state = mode === "sign-in" ? signInState : signUpState;
  const pending = mode === "sign-in" ? signInPending : signUpPending;

  const isSignIn = mode === "sign-in";

  return (
    <div>
      <h1 className="text-[22px] font-semibold tracking-tight text-[var(--text)]">
        {isSignIn ? "欢迎回到知见" : "创建知见账号"}
      </h1>
      <p className="mt-1.5 text-sm leading-6 text-[var(--muted)]">
        {isSignIn ? "登录你的私人知识库，随时查阅资料与对话。" : "注册后即可构建你的私人知识库。"}
      </p>
      <div
        role="tablist"
        aria-label="登录或注册"
        className="mt-6 mb-6 grid grid-cols-2 rounded-xl bg-[var(--ground)] p-1 text-sm"
      >
        <button
          type="button"
          role="tab"
          aria-selected={isSignIn}
          onClick={() => setMode("sign-in")}
          className={`rounded-lg border px-3 py-1.5 transition-colors ${
            isSignIn
              ? "border-[var(--border)] bg-[var(--surface)] font-medium text-[var(--text)]"
              : "border-transparent text-[var(--muted)] hover:text-[var(--text)]"
          }`}
        >
          登录
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={!isSignIn}
          onClick={() => setMode("sign-up")}
          className={`rounded-lg border px-3 py-1.5 transition-colors ${
            !isSignIn
              ? "border-[var(--border)] bg-[var(--surface)] font-medium text-[var(--text)]"
              : "border-transparent text-[var(--muted)] hover:text-[var(--text)]"
          }`}
        >
          注册
        </button>
      </div>
      <form action={isSignIn ? signInAction : signUpAction} className="space-y-4">
        <label className="block text-sm font-medium text-[var(--text)]">
          邮箱
          <Input
            name="email"
            type="email"
            autoComplete="email"
            required
            className="mt-1.5 h-10"
            placeholder="输入你的邮箱"
          />
        </label>
        <label className="block text-sm font-medium text-[var(--text)]">
          密码
          <Input
            name="password"
            type="password"
            autoComplete={isSignIn ? "current-password" : "new-password"}
            minLength={6}
            required
            className="mt-1.5 h-10"
            placeholder="至少 6 位"
          />
        </label>
        {state.error && (
          <p
            role="alert"
            className="rounded-lg border border-[#f0cfd1] bg-[#fdf2f2] px-3 py-2 text-sm text-[var(--negative)]"
          >
            {state.error}
          </p>
        )}
        {state.notice && (
          <p className="rounded-lg border border-[#c6e3dc] bg-[#edf7f4] px-3 py-2 text-sm text-[#14554d]">
            {state.notice}
          </p>
        )}
        <Button className="h-10 w-full" disabled={pending}>
          {pending ? "处理中…" : isSignIn ? "进入知识库" : "创建账户"}
        </Button>
      </form>
    </div>
  );
}
