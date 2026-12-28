import { createSlice, type PayloadAction } from "@reduxjs/toolkit";
import type { TenantInfo, TenantUsage } from "@/lib/platform-api";

export type TenantStatus = "idle" | "loading" | "switching" | "ready" | "error";

export interface TenantState {
  tenants: TenantInfo[];
  activeTenantId: string;
  usage: TenantUsage | null;
  status: TenantStatus;
  error: string | null;
}

const initialState: TenantState = {
  tenants: [],
  activeTenantId: "",
  usage: null,
  status: "idle",
  error: null,
};

const tenantSlice = createSlice({
  name: "tenant",
  initialState,
  reducers: {
    setTenantsLoading(state) {
      state.status = "loading";
      state.error = null;
    },
    setTenantsLoaded(
      state,
      action: PayloadAction<{ tenants: TenantInfo[]; activeTenantId?: string }>
    ) {
      const { tenants, activeTenantId } = action.payload;
      state.tenants = tenants;
      if (activeTenantId !== undefined && activeTenantId !== "") {
        state.activeTenantId = activeTenantId;
      } else if (
        state.activeTenantId &&
        tenants.some((t) => t.id === state.activeTenantId)
      ) {
        // Keep current activeTenantId
      } else {
        state.activeTenantId = tenants[0]?.id ?? "";
      }
      state.status = "ready";
      state.error = null;
    },
    setTenantsError(state, action: PayloadAction<string>) {
      state.status = "error";
      state.error = action.payload;
    },
    startTenantSwitch(state, _action: PayloadAction<string | undefined>) {
      state.status = "switching";
      state.error = null;
    },
    finishTenantSwitch(
      state,
      action: PayloadAction<
        string | { activeTenantId: string; usage?: TenantUsage | null }
      >
    ) {
      if (typeof action.payload === "string") {
        if (state.activeTenantId !== action.payload) {
          state.usage = null;
        }
        state.activeTenantId = action.payload;
      } else {
        const nextId = action.payload.activeTenantId;
        if (action.payload.usage !== undefined) {
          state.usage = action.payload.usage;
        } else if (state.activeTenantId !== nextId) {
          state.usage = null;
        }
        state.activeTenantId = nextId;
      }
      state.status = "ready";
      state.error = null;
    },
    setTenantUsage(state, action: PayloadAction<TenantUsage | null>) {
      state.usage = action.payload;
    },
  },
});

export const {
  setTenantsLoading,
  setTenantsLoaded,
  setTenantsError,
  startTenantSwitch,
  finishTenantSwitch,
  setTenantUsage,
} = tenantSlice.actions;

export default tenantSlice.reducer;
