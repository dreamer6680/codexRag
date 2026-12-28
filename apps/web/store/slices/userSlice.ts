import { createSlice, type PayloadAction } from "@reduxjs/toolkit";

export interface UserState {
  displayName: string | null;
  email: string | null;
}

const initialState: UserState = {
  displayName: null,
  email: null,
};

const userSlice = createSlice({
  name: "user",
  initialState,
  reducers: {
    setUserIdentity(
      state,
      action: PayloadAction<{ displayName?: string | null; email?: string | null }>
    ) {
      state.displayName = action.payload.displayName ?? null;
      state.email = action.payload.email ?? null;
    },
    clearUserIdentity(state) {
      state.displayName = null;
      state.email = null;
    },
  },
});

export const { setUserIdentity, clearUserIdentity } = userSlice.actions;

export default userSlice.reducer;
