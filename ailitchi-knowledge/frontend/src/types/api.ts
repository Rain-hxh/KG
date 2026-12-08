/**
 * 模块名称：前端 API 类型定义
 *
 * 职责：集中描述 Ailitchi Knowledge 后端 REST API 的请求与响应结构，避免页面重复声明字段。
 * 说明：字段与当前 backend/app 下的 Pydantic Schema 保持一致，不在前端引入 tenant/vector store/filter 等敏感覆盖参数。
 */

export interface UserRead {
  id: string;
  tenant_id: string;
  email: string;
  display_name: string;
  is_active: boolean;
  is_superuser: boolean;
}

export interface LoginRequest {
  tenant_slug: string;
  email: string;
  password: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
}

export interface UserCreateRequest {
  email: string;
  display_name: string;
  initial_password: string;
}

export interface KnowledgeBaseRead {
  id: string;
  tenant_id: string;
  name: string;
  description: string | null;
  visibility: string;
  status: string;
  metadata: Record<string, unknown>;
  owner_user_id: string | null;
  ogx_vector_store_id: string | null;
  created_by: string | null;
  updated_by: string | null;
  created_at: string;
  updated_at: string;
  deleted_at: string | null;
}

export interface KnowledgeBaseCreateRequest {
  name: string;
  description?: string | null;
  visibility?: string;
  metadata?: Record<string, unknown>;
}

export interface DocumentRead {
  id: string;
  tenant_id: string;
  knowledge_base_id: string;
  title: string;
  description: string | null;
  source_type: string;
  visibility: string;
  status: string;
  metadata: Record<string, unknown>;
  owner_user_id: string | null;
  current_version_id: string | null;
  created_by: string | null;
  updated_by: string | null;
  created_at: string;
  updated_at: string;
  deleted_at: string | null;
}

export interface DocumentCreateRequest {
  knowledge_base_id: string;
  title: string;
  description?: string | null;
  source_type?: string;
  visibility?: string;
  metadata?: Record<string, unknown>;
}

export interface DocumentVersionRead {
  id: string;
  tenant_id: string;
  document_id: string;
  knowledge_base_id: string;
  version_no: number;
  filename: string;
  mime_type: string | null;
  file_size: number | null;
  ogx_file_id: string | null;
  ogx_vector_store_file_id: string | null;
  file_status: string;
  index_status: string;
  error_code: string | null;
  error_message: string | null;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface DocumentVersionSyncStatusRead {
  document_version_id: string;
  ogx_file_id: string | null;
  ogx_vector_store_file_id: string | null;
  file_status: string;
  index_status: string;
  ogx_status: string | null;
  error_code: string | null;
  error_message: string | null;
}

export type PrincipalType = "USER" | "ROLE" | "DEPARTMENT";
export type ACLResourceType = "knowledge_base" | "document";

export interface ACLGrantRead {
  id: string;
  principal_type: PrincipalType;
  principal_id: string;
  principal_name: string;
  principal_detail: string | null;
  resource_type: ACLResourceType;
  permission_code: string;
  enabled: boolean;
}

export interface ACLUserPrincipalRead {
  id: string;
  display_name: string;
  email: string;
}

export interface ACLNamedPrincipalRead {
  id: string;
  name: string;
}

export interface ChatCitationRead {
  id: number;
  document_id: string;
  version_id: string;
  document_name: string;
  page_number: number | null;
  excerpt: string;
}

export interface ChatCompletionsResponse {
  answer: string;
  citations: ChatCitationRead[];
  finish_reason: "stop" | "no_context";
}

export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
}


export interface UserResourceDocumentRead {
  id: string;
  title: string;
}

export interface UserResourceAccessRead {
  knowledge_base_id: string;
  knowledge_base_name: string;
  all_documents: boolean;
  documents: UserResourceDocumentRead[];
}
