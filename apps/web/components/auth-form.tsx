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

  return (
    <div>
      <div className="mb-6 grid grid-cols-2 rounded-xl bg-[#f2f7f5] p-1 text-sm">
        <button
          type="button"
          onClick={() => setMode("sign-in")}
          className={`rounded-lg border px-3 py-1.5 transition-colors ${
            mode === "sign-in"
              ? "border-[#dfeae6] bg-white font-medium text-[#162422]"
              : "border-transparent text-[#5b6e6a] hover:text-[#162422]"
          }`}
        >
          登录
        </button>
        <button
          type="button"
          onClick={() => setMode("sign-up")}
          className={`rounded-lg border px-3 py-1.5 transition-colors ${
            mode === "sign-up"
              ? "border-[#dfeae6] bg-white font-medium text-[#162422]"
              : "border-transparent text-[#5b6e6a] hover:text-[#162422]"
          }`}
        >
          注册
        </button>
      </div>
      <form action={mode === "sign-in" ? signInAction : signUpAction} className="space-y-4">
        <label className="block text-sm font-medium text-[#162422]">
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
        <label className="block text-sm font-medium text-[#162422]">
          密码
          <Input
            name="password"
            type="password"
            autoComplete={mode === "sign-in" ? "current-password" : "new-password"}
            minLength={6}
            required
            className="mt-1.5 h-10"
            placeholder="至少 6 位"
          />
        </label>
        {state.error && (
          <p
            role="alert"
            className="rounded-lg border border-[#f0cfd1] bg-[#fdf2f2] px-3 py-2 text-sm text-[#c4363c]"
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
          {pending ? "处理中…" : mode === "sign-in" ? "进入知识库" : "创建账户"}
        </Button>
      </form>
    </div>
  );
}
