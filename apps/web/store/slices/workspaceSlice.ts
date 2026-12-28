import { createSlice, type PayloadAction } from "@reduxjs/toolkit";

export interface WorkspaceState {
  activeView: string;
  pendingRequests: number;
  loadingDocuments: boolean;
  loadingDetail: boolean;
  activeDetailId: string | null;
}

const initialState: WorkspaceState = {
  activeView: "documents",
  pendingRequests: 0,
  loadingDocuments: false,
  loadingDetail: false,
  activeDetailId: null,
};

const workspaceSlice = createSlice({
  name: "workspace",
  initialState,
  reducers: {
    setActiveView(state, action: PayloadAction<string>) {
      state.activeView = action.payload;
    },
    beginPendingRequest(state) {
      state.pendingRequests += 1;
    },
    endPendingRequest(state) {
      state.pendingRequests = Math.max(0, state.pendingRequests - 1);
    },
    setLoadingDocuments(state, action: PayloadAction<boolean>) {
      state.loadingDocuments = action.payload;
    },
    setLoadingDetail(
      state,
      action: PayloadAction<
        boolean | { loading: boolean; detailId?: string | null }
      >
    ) {
      if (typeof action.payload === "boolean") {
        state.loadingDetail = action.payload;
      } else {
        state.loadingDetail = action.payload.loading;
        if (action.payload.detailId !== undefined) {
          state.activeDetailId = action.payload.detailId;
        }
      }
    },
  },
});

export const {
  setActiveView,
  beginPendingRequest,
  endPendingRequest,
  setLoadingDocuments,
  setLoadingDetail,
} = workspaceSlice.actions;

export default workspaceSlice.reducer;
