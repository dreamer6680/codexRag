import { getAccessToken } from "@/lib/auth";
import { createRagGateway } from "@/lib/rag-gateway";

const localDevIdentity =
  process.env.NODE_ENV !== "production" &&
  process.env.LOCAL_DEV_AUTH_BYPASS === "true" &&
  process.env.LOCAL_DEV_USER_ID
    ? {
        userId: process.env.LOCAL_DEV_USER_ID,
        email: process.env.LOCAL_DEV_USER_EMAIL ?? "1468683855@qq.com",
      }
    : null;

export const ragFetch = createRagGateway(
  getAccessToken,
  fetch,
  process.env.RAG_API_URL ?? "http://localhost:8001",
  undefined,
  localDevIdentity,
);
