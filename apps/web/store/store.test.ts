import { describe, expect, it } from "vitest";
import { UI_CONFIG } from "@/lib/ui-config";
import type { TenantInfo, TenantUsage } from "@/lib/platform-api";
import { makeStore } from "./index";
import {
  hydrateUiConfig,
  resetUiConfig,
  setDensity,
  setDocInspectorOpen,
  setDocInspectorTab,
  setDocMdMode,
  setDocPdfLayout,
  setDocSplitRatio,
} from "./slices/uiConfigSlice";
import {
  finishTenantSwitch,
  setTenantsError,
  setTenantsLoaded,
  setTenantsLoading,
  setTenantUsage,
  startTenantSwitch,
} from "./slices/tenantSlice";
import { clearUserIdentity, setUserIdentity } from "./slices/userSlice";
import {
  beginPendingRequest,
  endPendingRequest,
  setActiveView,
  setLoadingDetail,
  setLoadingDocuments,
} from "./slices/workspaceSlice";

describe("Redux store slices", () => {
  it("handles uiConfig updates, clamping, hydration, and reset", () => {
    const store = makeStore();
    expect(store.getState().uiConfig.density).toBe(UI_CONFIG.density);
    expect(store.getState().uiConfig.docDetail).toEqual(UI_CONFIG.docDetail);

    store.dispatch(setDensity("compact"));
    store.dispatch(setDocMdMode("split"));
    store.dispatch(setDocPdfLayout("parsed"));
    store.dispatch(setDocInspectorOpen(false));
    store.dispatch(setDocInspectorTab("toc"));
    store.dispatch(setDocSplitRatio(99));

    const updated = store.getState().uiConfig;
    expect(updated.density).toBe("compact");
    expect(updated.docDetail).toEqual({
      mdMode: "split",
      pdfLayout: "parsed",
      inspectorOpen: false,
      inspectorTab: "toc",
      splitRatio: 85,
    });

    store.dispatch(
      hydrateUiConfig({
        density: "comfortable",
        docDetail: { mdMode: "raw", splitRatio: 10 },
      })
    );
    expect(store.getState().uiConfig.density).toBe("comfortable");
    expect(store.getState().uiConfig.docDetail.mdMode).toBe("raw");
    expect(store.getState().uiConfig.docDetail.splitRatio).toBe(25);

    store.dispatch(resetUiConfig());
    expect(store.getState().uiConfig.density).toBe(UI_CONFIG.density);
    expect(store.getState().uiConfig.docDetail).toEqual(UI_CONFIG.docDetail);
  });

  it("handles tenant loading, switching, usage, and errors", () => {
    const store = makeStore();
    const tenants: TenantInfo[] = [
      { id: "t1", slug: "personal-1", name: "a@b.com", role: "tenant_admin" },
      { id: "t2", slug: "org-2", name: "知见团队", role: "member" },
    ];
    const usage: TenantUsage = {
      tenant_id: "t1",
      used_tokens: 1200,
      monthly_token_quota: 100000,
    };

    store.dispatch(setTenantsLoading());
    expect(store.getState().tenant.status).toBe("loading");

    store.dispatch(setTenantsLoaded({ tenants }));
    expect(store.getState().tenant.status).toBe("ready");
    expect(store.getState().tenant.activeTenantId).toBe("t1");

    store.dispatch(setTenantUsage(usage));
    expect(store.getState().tenant.usage).toEqual(usage);

    store.dispatch(startTenantSwitch("t2"));
    expect(store.getState().tenant.status).toBe("switching");

    store.dispatch(finishTenantSwitch({ activeTenantId: "t2" }));
    expect(store.getState().tenant.status).toBe("ready");
    expect(store.getState().tenant.activeTenantId).toBe("t2");
    expect(store.getState().tenant.usage).toBeNull();

    store.dispatch(setTenantsError("network error"));
    expect(store.getState().tenant.status).toBe("error");
    expect(store.getState().tenant.error).toBe("network error");
  });

  it("handles user identity set and clear", () => {
    const store = makeStore();
    store.dispatch(
      setUserIdentity({ displayName: "李明", email: "liming@example.com" })
    );
    expect(store.getState().user).toEqual({
      displayName: "李明",
      email: "liming@example.com",
    });

    store.dispatch(clearUserIdentity());
    expect(store.getState().user).toEqual({
      displayName: null,
      email: null,
    });
  });

  it("handles workspace pending request counter and loading states", () => {
    const store = makeStore();

    store.dispatch(setActiveView("chat"));
    store.dispatch(beginPendingRequest());
    store.dispatch(beginPendingRequest());
    store.dispatch(endPendingRequest());
    store.dispatch(setLoadingDocuments(true));
    store.dispatch(setLoadingDetail({ loading: true, detailId: "doc-42" }));

    expect(store.getState().workspace).toEqual({
      activeView: "chat",
      pendingRequests: 1,
      loadingDocuments: true,
      loadingDetail: true,
      activeDetailId: "doc-42",
    });

    store.dispatch(endPendingRequest());
    store.dispatch(endPendingRequest());
    expect(store.getState().workspace.pendingRequests).toBe(0);
  });
});
