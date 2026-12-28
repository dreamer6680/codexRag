import { createClient } from "@/lib/supabase/server";
import { accessTokenFromSession } from "@/lib/session";

export async function getAccessToken(): Promise<string | null> {
  if (!isSupabaseConfigured()) return null;
  const supabase = await createClient();
  // Read the JWT from the session cookie locally instead of making a ~450ms
  // cloud round-trip to Supabase on every API call. FastAPI cryptographically
  // verifies the token's signature, issuer, audience, and expiry via JWKS.
  const { data, error } = await supabase.auth.getSession();
  if (error) return null;
  return accessTokenFromSession(data.session);
}

export function isSupabaseConfigured(): boolean {
  return Boolean(
    process.env.NEXT_PUBLIC_SUPABASE_URL &&
    process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY,
  );
}
