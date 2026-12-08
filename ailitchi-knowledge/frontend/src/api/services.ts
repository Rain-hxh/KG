/**
 * 模块名称：业务 API 服务封装
 *
 * 职责：按照后端已冻结的 REST 契约封装认证、用户、知识库、文档版本、ACL 与 RAG Chat 请求。
 * 说明：页面只调用本文件，不直接拼接敏感检索参数，便于后续统一调整接口契约。
 */

import { AUTH_EXPIRED_EVENT, TOKEN_STORAGE_KEY, apiClient } from "./client";
import type {
  ACLGrantRead,
  ACLNamedPrincipalRead,
  ACLUserPrincipalRead,
  ChatCitationRead,
  ChatCompletionsResponse,
  ChatMessage,
  DocumentCreateRequest,
  DocumentRead,
  DocumentVersionRead,
  DocumentVersionSyncStatusRead,
  KnowledgeBaseCreateRequest,
  KnowledgeBaseRead,
  LoginRequest,
  PrincipalType,
  TokenResponse,
  UserCreateRequest,
  UserRead,
  UserResourceAccessRead,
} from "../types/api";

type ChatStreamHandlers = {
  onMeta?: (data: { request_id: string; knowledge_base_id: string }) => void;
  onSources?: (data: { citations: ChatCitationRead[] }) => void;
  onDelta?: (data: { text: string }) => void;
  onDone?: (data: { finish_reason: "stop" | "no_context" }) => void;
};

const getStreamingErrorMessage = async (response: Response) => {
  let detail: unknown;
  try {
    const body = await response.json();
    detail = body?.detail;
  } catch {
    detail = undefined;
  }

  const backendDetail = typeof detail === "string" ? detail : undefined;
  if (response.status === 401) return "登录已失效，请重新登录。";
  if (response.status === 403) return "当前账号没有执行此操作的权限。";
  if (response.status === 409) return backendDetail || "当前操作与已有状态冲突。";
  if (response.status === 422) return "提交的数据格式不正确。";
  if (response.status === 502 || response.status === 503) return "知识服务暂时不可用。";
  if (response.status === 504) return "知识服务响应超时。";
  return backendDetail || "请求失败，请稍后重试。";
};

const dispatchStreamEvent = (
  eventName: string | undefined,
  data: unknown,
  handlers: ChatStreamHandlers,
  doneState: { called: boolean },
) => {
  if (eventName === "meta") {
    handlers.onMeta?.(data as { request_id: string; knowledge_base_id: string });
    return;
  }
  if (eventName === "sources") {
    handlers.onSources?.(data as { citations: ChatCitationRead[] });
    return;
  }
  if (eventName === "delta") {
    const delta = data as { text?: string };
    if (delta.text) handlers.onDelta?.({ text: delta.text });
    return;
  }
  if (eventName === "done" && !doneState.called) {
    doneState.called = true;
    handlers.onDone?.(data as { finish_reason: "stop" | "no_context" });
  }
};

const processSseBlock = (
  block: string,
  handlers: ChatStreamHandlers,
  doneState: { called: boolean },
) => {
  const lines = block.split("\n");
  const eventLine = lines.find((line) => line.startsWith("event:"));
  const dataLines = lines.filter((line) => line.startsWith("data:"));
  const eventName = eventLine?.slice("event:".length).trim();
  const dataText = dataLines.map((line) => line.slice("data:".length).trim()).join("\n");
  if (!eventName || !dataText) return;

  const data = JSON.parse(dataText);
  dispatchStreamEvent(eventName, data, handlers, doneState);
};

export const authApi = {
  async login(payload: LoginRequest) {
    const { data } = await apiClient.post<TokenResponse>("/auth/login", payload);
    return data;
  },
  async me() {
    const { data } = await apiClient.get<UserRead>("/auth/me");
    return data;
  },
};

export const userApi = {
  async list(q?: string) {
    const { data } = await apiClient.get<UserRead[]>("/users", { params: q ? { q } : undefined });
    return data;
  },
  async create(payload: UserCreateRequest) {
    const { data } = await apiClient.post<UserRead>("/users", payload);
    return data;
  },
  async remove(userId: string) {
    await apiClient.delete(`/users/${userId}`);
  },
  async resourceAccess(userId: string) {
    const { data } = await apiClient.get<UserResourceAccessRead[]>(`/users/${userId}/resource-access`);
    return data;
  },
};

export const knowledgeApi = {
  async listKnowledgeBases() {
    const { data } = await apiClient.get<KnowledgeBaseRead[]>("/knowledge-bases");
    return data;
  },
  async createKnowledgeBase(payload: KnowledgeBaseCreateRequest) {
    const { data } = await apiClient.post<KnowledgeBaseRead>("/knowledge-bases", payload);
    return data;
  },
  async deleteKnowledgeBase(knowledgeBaseId: string) {
    const { data } = await apiClient.delete<KnowledgeBaseRead>(`/knowledge-bases/${knowledgeBaseId}`);
    return data;
  },
  async listDocuments(knowledgeBaseId?: string) {
    const { data } = await apiClient.get<DocumentRead[]>("/documents", {
      params: knowledgeBaseId ? { knowledge_base_id: knowledgeBaseId } : undefined,
    });
    return data;
  },
  async createDocument(payload: DocumentCreateRequest) {
    const { data } = await apiClient.post<DocumentRead>("/documents", payload);
    return data;
  },
  async deleteDocument(documentId: string) {
    const { data } = await apiClient.delete<DocumentRead>(`/documents/${documentId}`);
    return data;
  },
  async listVersions(documentId: string) {
    const { data } = await apiClient.get<DocumentVersionRead[]>(`/documents/${documentId}/versions`);
    return data;
  },
  async createVersion(documentId: string, file: File) {
    const { data } = await apiClient.post<DocumentVersionRead>(`/documents/${documentId}/versions`, {
      filename: file.name,
      mime_type: file.type || null,
      file_size: file.size,
    });
    return data;
  },
  async uploadVersion(documentId: string, versionId: string, file: File) {
    const { data } = await apiClient.post<DocumentVersionRead>(
      `/documents/${documentId}/versions/${versionId}/upload`,
      file,
      {
        params: { filename: file.name },
        headers: { "Content-Type": file.type || "application/octet-stream" },
        timeout: 3_600_000,
      },
    );
    return data;
  },
  async getSyncStatus(documentId: string, versionId: string) {
    const { data } = await apiClient.get<DocumentVersionSyncStatusRead>(
      `/documents/${documentId}/versions/${versionId}/sync-status`,
    );
    return data;
  },
  async activateVersion(documentId: string, versionId: string) {
    const { data } = await apiClient.post<DocumentVersionRead>(
      `/documents/${documentId}/versions/${versionId}/activate`,
    );
    return data;
  },
};

export const aclApi = {
  async listKbGrants(kbId: string) {
    const { data } = await apiClient.get<ACLGrantRead[]>(`/knowledge-bases/${kbId}/grants`);
    return data;
  },
  async listDocumentGrants(documentId: string) {
    const { data } = await apiClient.get<ACLGrantRead[]>(`/documents/${documentId}/grants`);
    return data;
  },
  async grantKb(kbId: string, principalType: PrincipalType, principalId: string) {
    const { data } = await apiClient.post<ACLGrantRead>(`/knowledge-bases/${kbId}/grants`, {
      principal_type: principalType,
      principal_id: principalId,
    });
    return data;
  },
  async grantDocument(documentId: string, principalType: PrincipalType, principalId: string) {
    const { data } = await apiClient.post<ACLGrantRead>(`/documents/${documentId}/grants`, {
      principal_type: principalType,
      principal_id: principalId,
    });
    return data;
  },
  async revokeKb(kbId: string, grantId: string) {
    await apiClient.delete(`/knowledge-bases/${kbId}/grants/${grantId}`);
  },
  async revokeDocument(documentId: string, grantId: string) {
    await apiClient.delete(`/documents/${documentId}/grants/${grantId}`);
  },
  async searchUsers(kbId: string, q?: string) {
    const { data } = await apiClient.get<ACLUserPrincipalRead[]>(
      `/knowledge-bases/${kbId}/acl-principals/users`,
      { params: q ? { q } : undefined },
    );
    return data;
  },
  async searchRoles(kbId: string, q?: string) {
    const { data } = await apiClient.get<ACLNamedPrincipalRead[]>(
      `/knowledge-bases/${kbId}/acl-principals/roles`,
      { params: q ? { q } : undefined },
    );
    return data;
  },
  async searchDepartments(kbId: string, q?: string) {
    const { data } = await apiClient.get<ACLNamedPrincipalRead[]>(
      `/knowledge-bases/${kbId}/acl-principals/departments`,
      { params: q ? { q } : undefined },
    );
    return data;
  },
};

export const chatApi = {
  async complete(
    knowledgeBaseId: string,
    messages: ChatMessage[],
    documentIds?: string[],
    thinking = false,
  ) {
    const { data } = await apiClient.post<ChatCompletionsResponse>("/chat/completions", {
      knowledge_base_id: knowledgeBaseId,
      document_ids: documentIds && documentIds.length > 0 ? documentIds : undefined,
      messages,
      stream: false,
      thinking,
    });
    return data;
  },
  async stream(
    knowledgeBaseId: string,
    messages: ChatMessage[],
    documentIds: string[] | undefined,
    handlers: ChatStreamHandlers,
    thinking = false,
  ) {
    const baseURL = String(apiClient.defaults.baseURL || "/api/v1").replace(/\/$/, "");
    const token = localStorage.getItem(TOKEN_STORAGE_KEY);
    const response = await fetch(`${baseURL}/chat/completions`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "text/event-stream",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify({
        knowledge_base_id: knowledgeBaseId,
        document_ids: documentIds && documentIds.length > 0 ? documentIds : undefined,
        messages,
        stream: true,
        thinking,
      }),
    });

    if (!response.ok) {
      if (response.status === 401) {
        localStorage.removeItem(TOKEN_STORAGE_KEY);
        window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
      }
      throw new Error(await getStreamingErrorMessage(response));
    }

    if (!response.body) {
      throw new Error("知识服务暂时不可用。");
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder("utf-8");
    const doneState = { called: false };
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      buffer = buffer.replace(/\r\n/g, "\n");

      let separatorIndex = buffer.indexOf("\n\n");
      while (separatorIndex !== -1) {
        const block = buffer.slice(0, separatorIndex).trim();
        buffer = buffer.slice(separatorIndex + 2);
        if (block) processSseBlock(block, handlers, doneState);
        separatorIndex = buffer.indexOf("\n\n");
      }
    }

    buffer += decoder.decode();
    buffer = buffer.replace(/\r\n/g, "\n").trim();
    if (buffer) processSseBlock(buffer, handlers, doneState);
  },
};
