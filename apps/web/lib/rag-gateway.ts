export type TokenProvider = () => Promise<string | null>;
export type Fetcher = (input: string | URL | Request, init?: RequestInit) => Promise<Response>;
export type RagRequestInit = RequestInit & { timeoutMs?: number };
export interface DevIdentity {
  userId: string;
  email?: string;
}

const DEFAULT_UPSTREAM_TIMEOUT_MS = 120_000;

function composeSignal(
  signal?: AbortSignal | null,
  timeoutMs = DEFAULT_UPSTREAM_TIMEOUT_MS,
): AbortSignal | undefined {
  if (timeoutMs <= 0 || typeof AbortSignal.timeout !== "function") {
    return signal ?? undefined;
  }
  const timeoutSignal = AbortSignal.timeout(timeoutMs);
  if (!signal) return timeoutSignal;
  if (typeof AbortSignal.any === "function") {
    return AbortSignal.any([signal, timeoutSignal]);
  }
  return signal;
}

export function createRagGateway(
  getToken: TokenProvider,
  fetcher: Fetcher,
  baseUrl: string,
  defaultTimeoutMs = DEFAULT_UPSTREAM_TIMEOUT_MS,
  devIdentity: DevIdentity | null = null,
) {
  return async (path: string, init: RagRequestInit = {}): Promise<Response> => {
    const token = await getToken();
    const { timeoutMs = defaultTimeoutMs, ...fetchInit } = init;
    const headers = new Headers(fetchInit.headers);
    if (token) {
      headers.set("authorization", `Bearer ${token}`);
    } else if (devIdentity?.userId) {
      headers.set("x-dev-user-id", devIdentity.userId);
      if (devIdentity.email) {
        headers.set("x-dev-user-email", devIdentity.email);
      }
    } else {
      return Response.json({ detail: "请先登录" }, { status: 401 });
    }
    try {
      return await fetcher(`${baseUrl.replace(/\/$/, "")}${path}`, {
        ...fetchInit,
        headers,
        signal: composeSignal(fetchInit.signal, timeoutMs),
        cache: "no-store",
      });
    } catch {
      return Response.json({ detail: "无法连接本地 RAG 服务" }, { status: 503 });
    }
  };
}
