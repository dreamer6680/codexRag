import { createSlice, type PayloadAction } from "@reduxjs/toolkit";
import {
  UI_CONFIG,
  type DocInspectorTab,
  type DocMdMode,
  type DocPdfLayout,
  type UiDensity,
  type UiDocDetailConfig,
} from "@/lib/ui-config";

export interface UiConfigState {
  density: UiDensity;
  tooltipDelayMs: number;
  loadingDelayMs: number;
  docDetail: UiDocDetailConfig;
}

export interface HydrateUiConfigPayload {
  density?: UiDensity;
  tooltipDelayMs?: number;
  loadingDelayMs?: number;
  docDetail?: Partial<UiDocDetailConfig>;
}

const VALID_DENSITIES: Record<UiDensity, true> = {
  comfortable: true,
  compact: true,
};
const VALID_MD_MODES: Record<DocMdMode, true> = {
  reader: true,
  split: true,
  raw: true,
};
const VALID_PDF_LAYOUTS: Record<DocPdfLayout, true> = {
  split: true,
  pdf: true,
  parsed: true,
};
const VALID_INSPECTOR_TABS: Record<DocInspectorTab, true> = {
  chunks: true,
  toc: true,
};

function isValidKey<T extends string>(
  table: Record<T, true>,
  value: unknown
): value is T {
  return typeof value === "string" && Object.prototype.hasOwnProperty.call(table, value);
}

function clampSplitRatio(ratio: number): number {
  if (!Number.isFinite(ratio)) return UI_CONFIG.docDetail.splitRatio;
  return Math.min(85, Math.max(25, Math.round(ratio)));
}

function createInitialState(): UiConfigState {
  return {
    density: UI_CONFIG.density,
    tooltipDelayMs: UI_CONFIG.tooltipDelayMs,
    loadingDelayMs: UI_CONFIG.loadingDelayMs,
    docDetail: {
      ...UI_CONFIG.docDetail,
    },
  };
}

const initialState: UiConfigState = createInitialState();

const uiConfigSlice = createSlice({
  name: "uiConfig",
  initialState,
  reducers: {
    setDensity(state, action: PayloadAction<UiDensity>) {
      if (isValidKey(VALID_DENSITIES, action.payload)) {
        state.density = action.payload;
      }
    },
    setDocMdMode(state, action: PayloadAction<DocMdMode>) {
      if (isValidKey(VALID_MD_MODES, action.payload)) {
        state.docDetail.mdMode = action.payload;
      }
    },
    setDocPdfLayout(state, action: PayloadAction<DocPdfLayout>) {
      if (isValidKey(VALID_PDF_LAYOUTS, action.payload)) {
        state.docDetail.pdfLayout = action.payload;
      }
    },
    setDocInspectorOpen(state, action: PayloadAction<boolean>) {
      state.docDetail.inspectorOpen = Boolean(action.payload);
    },
    setDocInspectorTab(state, action: PayloadAction<DocInspectorTab>) {
      if (isValidKey(VALID_INSPECTOR_TABS, action.payload)) {
        state.docDetail.inspectorTab = action.payload;
      }
    },
    setDocSplitRatio(state, action: PayloadAction<number>) {
      state.docDetail.splitRatio = clampSplitRatio(action.payload);
    },
    hydrateUiConfig(state, action: PayloadAction<HydrateUiConfigPayload>) {
      const payload = action.payload;
      if (!payload || typeof payload !== "object") return;

      if (isValidKey(VALID_DENSITIES, payload.density)) {
        state.density = payload.density;
      }
      if (
        typeof payload.tooltipDelayMs === "number" &&
        Number.isFinite(payload.tooltipDelayMs) &&
        payload.tooltipDelayMs >= 0
      ) {
        state.tooltipDelayMs = payload.tooltipDelayMs;
      }
      if (
        typeof payload.loadingDelayMs === "number" &&
        Number.isFinite(payload.loadingDelayMs) &&
        payload.loadingDelayMs >= 0
      ) {
        state.loadingDelayMs = payload.loadingDelayMs;
      }

      if (payload.docDetail && typeof payload.docDetail === "object") {
        const { mdMode, pdfLayout, inspectorOpen, inspectorTab, splitRatio } =
          payload.docDetail;
        if (isValidKey(VALID_MD_MODES, mdMode)) {
          state.docDetail.mdMode = mdMode;
        }
        if (isValidKey(VALID_PDF_LAYOUTS, pdfLayout)) {
          state.docDetail.pdfLayout = pdfLayout;
        }
        if (typeof inspectorOpen === "boolean") {
          state.docDetail.inspectorOpen = inspectorOpen;
        }
        if (isValidKey(VALID_INSPECTOR_TABS, inspectorTab)) {
          state.docDetail.inspectorTab = inspectorTab;
        }
        if (typeof splitRatio === "number" && Number.isFinite(splitRatio)) {
          state.docDetail.splitRatio = clampSplitRatio(splitRatio);
        }
      }
    },
    resetUiConfig() {
      return createInitialState();
    },
  },
});

export const {
  setDensity,
  setDocMdMode,
  setDocPdfLayout,
  setDocInspectorOpen,
  setDocInspectorTab,
  setDocSplitRatio,
  hydrateUiConfig,
  resetUiConfig,
} = uiConfigSlice.actions;

export default uiConfigSlice.reducer;
