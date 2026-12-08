/**
 * 模块名称：认证状态 Store
 *
 * 职责：保存当前用户、登录状态与初始化状态，并持久化 access token。
 * 说明：用户身份以 /auth/me 返回值为准；退出或收到 401 时立即清除本地 token。
 */

import { create } from "zustand";
import { authApi } from "../api/services";
import { AUTH_EXPIRED_EVENT, TOKEN_STORAGE_KEY } from "../api/client";
import type { LoginRequest, UserRead } from "../types/api";

interface AuthState {
  user: UserRead | null;
  initializing: boolean;
  login: (payload: LoginRequest) => Promise<void>;
  restore: () => Promise<void>;
  logout: () => void;
}

export const useAuthStore = create<AuthState>((set, get) => ({
  user: null,
  initializing: true,
  async login(payload) {
    const token = await authApi.login(payload);
    localStorage.setItem(TOKEN_STORAGE_KEY, token.access_token);
    const user = await authApi.me();
    set({ user, initializing: false });
  },
  async restore() {
    const token = localStorage.getItem(TOKEN_STORAGE_KEY);
    if (!token) {
      set({ user: null, initializing: false });
      return;
    }
    try {
      const user = await authApi.me();
      set({ user, initializing: false });
    } catch {
      localStorage.removeItem(TOKEN_STORAGE_KEY);
      set({ user: null, initializing: false });
    }
  },
  logout() {
    const currentUserId = get().user?.id;
    if (currentUserId) {
      sessionStorage.removeItem(`ailitchi-chat:${currentUserId}`);
    }
    localStorage.removeItem(TOKEN_STORAGE_KEY);
    set({ user: null, initializing: false });
  },
}));

window.addEventListener(AUTH_EXPIRED_EVENT, () => {
  useAuthStore.getState().logout();
});
