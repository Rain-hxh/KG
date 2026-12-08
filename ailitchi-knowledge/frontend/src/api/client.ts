/**
 * 模块名称：HTTP API 客户端
 *
 * 职责：统一配置 Axios、自动注入 Bearer Token，并将 401 认证失效广播给登录态管理层。
 * 安全边界：客户端只发送业务 API 所需字段，不注入 tenant_id、OGX vector store id 或自定义检索过滤器。
 */

import axios, { AxiosError } from "axios";

export const TOKEN_STORAGE_KEY = "ailitchi_access_token";
export const AUTH_EXPIRED_EVENT = "ailitchi:auth-expired";

export const apiClient = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || "/api/v1",
  timeout: 3_600_000,
});

apiClient.interceptors.request.use((config) => {
  const token = localStorage.getItem(TOKEN_STORAGE_KEY);
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

apiClient.interceptors.response.use(
  (response) => response,
  (error: AxiosError) => {
    if (error.response?.status === 401) {
      localStorage.removeItem(TOKEN_STORAGE_KEY);
      window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
    }
    return Promise.reject(error);
  },
);

export function getApiErrorMessage(error: unknown): string {
  if (!axios.isAxiosError(error)) {
    return "发生未知错误，请稍后重试。";
  }

  const status = error.response?.status;
  const responseData = error.response?.data as { detail?: unknown } | undefined;
  const detail = responseData?.detail;
  const detailText = typeof detail === "string" ? detail : undefined;

  if (status === 401) return "登录已失效，请重新登录。";
  if (status === 403) return "当前账号没有执行此操作的权限。";
  if (status === 409) return detailText || "当前操作与已有状态冲突。";
  if (status === 422) return "提交的数据格式不正确，请检查必填项和字段长度。";
  if (status === 502 || status === 503) return "知识服务暂时不可用，请稍后重试。";
  if (status === 504) return "知识服务响应超时，请稍后重试。";
  return detailText || error.message || "请求失败，请稍后重试。";
}
