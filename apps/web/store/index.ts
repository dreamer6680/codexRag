import {
  combineReducers,
  configureStore,
  type EnhancedStore,
} from "@reduxjs/toolkit";
import uiConfigReducer, { type UiConfigState } from "./slices/uiConfigSlice";
import tenantReducer, { type TenantState } from "./slices/tenantSlice";
import userReducer, { type UserState } from "./slices/userSlice";
import workspaceReducer, { type WorkspaceState } from "./slices/workspaceSlice";

export interface RootState {
  uiConfig: UiConfigState;
  tenant: TenantState;
  user: UserState;
  workspace: WorkspaceState;
}

const rootReducer = combineReducers({
  uiConfig: uiConfigReducer,
  tenant: tenantReducer,
  user: userReducer,
  workspace: workspaceReducer,
});

export type AppStore = EnhancedStore<RootState>;
export type AppDispatch = AppStore["dispatch"];

export function makeStore(preloadedState?: Partial<RootState>): AppStore {
  return configureStore({
    reducer: rootReducer,
    preloadedState,
  });
}
