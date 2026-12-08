/**
 * 模块名称：前端应用路由入口
 *
 * 职责：初始化登录态并注册 Pilot 所需页面路由；未登录用户统一重定向到登录页。
 */

import { Spin } from "antd";
import { useEffect, type ReactNode } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { AppLayout } from "../components/AppLayout";
import { AclPage } from "../pages/AclPage";
import { ChatPage } from "../pages/ChatPage";
import { DocumentsPage } from "../pages/DocumentsPage";
import { KnowledgeBasesPage } from "../pages/KnowledgeBasesPage";
import { LoginPage } from "../pages/LoginPage";
import { SystemPage } from "../pages/SystemPage";
import { UsersPage } from "../pages/UsersPage";
import { useAuthStore } from "../store/auth";

function ProtectedLayout() {
  const user = useAuthStore((state) => state.user);
  const location = useLocation();
  if (!user) return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  return <AppLayout />;
}


function SuperuserOnly({ children }: { children: ReactNode }) {
  const user = useAuthStore((state) => state.user);
  if (!user?.is_superuser) return <Navigate to="/chat" replace />;
  return <>{children}</>;
}

export function App() {
  const initializing = useAuthStore((state) => state.initializing);
  const restore = useAuthStore((state) => state.restore);

  useEffect(() => { void restore(); }, [restore]);

  if (initializing) {
    return <div className="app-loading"><Spin size="large" tip="正在恢复登录状态…" /></div>;
  }

  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route element={<ProtectedLayout />}>
        <Route path="/chat" element={<ChatPage />} />
        <Route path="/knowledge-bases" element={<KnowledgeBasesPage />} />
        <Route path="/documents" element={<DocumentsPage />} />
        <Route path="/acl" element={<SuperuserOnly><AclPage /></SuperuserOnly>} />
        <Route path="/users" element={<SuperuserOnly><UsersPage /></SuperuserOnly>} />
        <Route path="/account" element={<SystemPage />} />
        <Route path="/system" element={<Navigate to="/account" replace />} />
      </Route>
      <Route path="*" element={<Navigate to="/chat" replace />} />
    </Routes>
  );
}
