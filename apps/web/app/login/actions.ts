"use server";

import { redirect } from "next/navigation";
import { createClient } from "@/lib/supabase/server";

export type AuthState = { error?: string; notice?: string };

function fields(formData: FormData) {
  return {
    email: String(formData.get("email") || "").trim(),
    password: String(formData.get("password") || ""),
  };
}

function mapSignUpError(message: string): string {
  const lower = message.toLowerCase();
  if (lower.includes("already registered") || lower.includes("already exists")) {
    return "该邮箱已注册，请直接登录";
  }
  if (lower.includes("invalid email") || lower.includes("email address")) {
    return "请输入有效的邮箱地址";
  }
  if (lower.includes("password")) {
    return "密码不符合要求，请至少输入 6 位字符";
  }
  if (lower.includes("rate limit") || lower.includes("too many")) {
    return "操作过于频繁，请稍后再试";
  }
  return "注册失败，请稍后重试";
}

export async function signIn(_state: AuthState, formData: FormData): Promise<AuthState> {
  const { email, password } = fields(formData);
  if (!email || password.trim().length < 6) return { error: "请输入有效邮箱和至少 6 位密码" };
  const supabase = await createClient();
  const { error } = await supabase.auth.signInWithPassword({ email, password });
  if (error) return { error: "邮箱或密码不正确" };
  redirect("/");
}

export async function signUp(_state: AuthState, formData: FormData): Promise<AuthState> {
  const { email, password } = fields(formData);
  if (!email || password.trim().length < 6) return { error: "请输入有效邮箱和至少 6 位密码" };
  const supabase = await createClient();
  const { data, error } = await supabase.auth.signUp({ email, password });
  if (error) return { error: mapSignUpError(error.message) };
  if (!data.session) return { notice: "注册成功，请查收验证邮件后登录" };
  redirect("/");
}

export async function signOut() {
  const supabase = await createClient();
  const { error } = await supabase.auth.signOut();
  if (error) {
    console.error("Sign out failed:", error.message);
  }
  redirect("/login");
}
