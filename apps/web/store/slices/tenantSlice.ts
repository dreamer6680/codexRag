import { createSlice, type PayloadAction } from "@reduxjs/toolkit";
import type { AgentProfile, TenantInfo, TenantUsage } from "@/lib/platform-api";

export type TenantStatus = "idle" | "loading" | "switching" | "ready" | "error";

export interface TenantState {
  tenants: TenantInfo[];
  activeTenantId: string;
  agents: AgentProfile[];
  activeAgentId: string;
  loadingAgents: boolean;
  usage: TenantUsage | null;
  status: TenantStatus;
  error: string | null;
}

const initialState: TenantState = {
  tenants: [],
  activeTenantId: "",
  agents: [],
  activeAgentId: "",
  loadingAgents: false,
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
      state.loadingAgents = false;
    },
    startTenantSwitch(state, _action: PayloadAction<string | undefined>) {
      state.status = "switching";
      state.error = null;
      state.agents = [];
      state.activeAgentId = "";
      state.loadingAgents = true;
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
    setTenantAgentsLoading(state, action: PayloadAction<boolean>) {
      state.loadingAgents = action.payload;
    },
    setTenantAgents(
      state,
      action: PayloadAction<{ agents: AgentProfile[]; preferredAgentId?: string }>
    ) {
      const { agents, preferredAgentId } = action.payload;
      state.agents = agents;
      const nextAgentId =
        (preferredAgentId && agents.some((agent) => agent.id === preferredAgentId)
          ? preferredAgentId
          : undefined) ??
        agents.find((agent) => agent.is_default)?.id ??
        agents[0]?.id ??
        "";
      state.activeAgentId = nextAgentId;
      state.loadingAgents = false;
    },
    setActiveAgentId(state, action: PayloadAction<string>) {
      state.activeAgentId = action.payload;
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
  setTenantAgentsLoading,
  setTenantAgents,
  setActiveAgentId,
} = tenantSlice.actions;

export default tenantSlice.reducer;
