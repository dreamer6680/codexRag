"use client";

import { useEffect, useRef, type ReactNode } from "react";
import { Provider } from "react-redux";
import * as Tooltip from "@radix-ui/react-tooltip";
import { Toaster } from "sonner";
import { UI_CONFIG, UI_CONFIG_STORAGE_KEY } from "@/lib/ui-config";
import { makeStore, type AppStore } from "./index";
import {
  hydrateUiConfig,
  type HydrateUiConfigPayload,
} from "./slices/uiConfigSlice";

export function AppProviders({ children }: { children: ReactNode }) {
  const storeRef = useRef<AppStore | null>(null);
  if (!storeRef.current) {
    storeRef.current = makeStore();
  }

  useEffect(() => {
    const store = storeRef.current;
    if (!store) return;

    try {
      const raw = window.localStorage.getItem(UI_CONFIG_STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw) as HydrateUiConfigPayload;
        store.dispatch(hydrateUiConfig(parsed));
      }
    } catch {
      // Ignore corrupted localStorage payloads
    }

    let prevUiConfig = store.getState().uiConfig;
    document.documentElement.dataset.density = prevUiConfig.density;

    const unsubscribe = store.subscribe(() => {
      const nextUiConfig = store.getState().uiConfig;
      if (nextUiConfig === prevUiConfig) return;
      prevUiConfig = nextUiConfig;

      document.documentElement.dataset.density = nextUiConfig.density;
      try {
        window.localStorage.setItem(
          UI_CONFIG_STORAGE_KEY,
          JSON.stringify(nextUiConfig)
        );
      } catch {
        // Ignore storage quota or private mode errors
      }
    });

    return unsubscribe;
  }, []);

  return (
    <Provider store={storeRef.current}>
      <Tooltip.Provider delayDuration={UI_CONFIG.tooltipDelayMs}>
        {children}
        <Toaster position="top-right" richColors closeButton />
      </Tooltip.Provider>
    </Provider>
  );
}
