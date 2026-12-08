/**
 * 模块名称：应用主布局
 *
 * 职责：提供 Pilot 版统一侧边导航、用户信息、退出入口和页面内容区域。
 * 说明：管理入口保留展示，最终权限仍完全由后端 RBAC/ACL 决定；前端不把菜单隐藏当作安全措施。
 */

import {
  ApartmentOutlined,
  DatabaseOutlined,
  FileTextOutlined,
  LockOutlined,
  LogoutOutlined,
  MessageOutlined,
  TeamOutlined,
} from "@ant-design/icons";
import { Avatar, Button, Layout, Menu, Space, Typography } from "antd";
import { useMemo } from "react";
import { Outlet, useLocation, useNavigate } from "react-router-dom";
import { useAuthStore } from "../store/auth";

const { Header, Sider, Content } = Layout;

export function AppLayout() {
  const navigate = useNavigate();
  const location = useLocation();
  const user = useAuthStore((state) => state.user);
  const logout = useAuthStore((state) => state.logout);

  const selectedKey = useMemo(() => {
    const first = `/${location.pathname.split("/").filter(Boolean)[0] || "chat"}`;
    return first;
  }, [location.pathname]);

  return (
    <Layout className="main-layout">
      <Sider width={232} theme="light" className="app-sider">
        <div className="brand-block">
          <div className="brand-mark">荔</div>
          <div>
            <Typography.Text strong>Ailitchi Knowledge</Typography.Text>
            <div className="brand-subtitle">企业知识试用版</div>
          </div>
        </div>
        <Menu
          mode="inline"
          selectedKeys={[selectedKey]}
          onClick={({ key }) => navigate(key)}
          items={[
            { key: "/chat", icon: <MessageOutlined />, label: "知识问答" },
            { key: "/knowledge-bases", icon: <DatabaseOutlined />, label: "知识库" },
            { key: "/documents", icon: <FileTextOutlined />, label: "文档管理" },
            ...(user?.is_superuser ? [
              { key: "/acl", icon: <LockOutlined />, label: "ACL 权限" },
              { key: "/users", icon: <TeamOutlined />, label: "员工账号" },
            ] : []),
            { key: "/account", icon: <ApartmentOutlined />, label: "当前账号" },
          ]}
        />
      </Sider>
      <Layout>
        <Header className="top-header">
          <div />
          <Space size={12}>
            <Avatar>{user?.display_name?.slice(0, 1).toUpperCase() || "U"}</Avatar>
            <div className="user-summary">
              <Typography.Text strong>{user?.display_name}</Typography.Text>
              <Typography.Text type="secondary" className="user-email">{user?.email}</Typography.Text>
            </div>
            <Button
              icon={<LogoutOutlined />}
              onClick={() => {
                logout();
                navigate("/login", { replace: true });
              }}
            >
              退出
            </Button>
          </Space>
        </Header>
        <Content className="page-content">
          <Outlet />
        </Content>
      </Layout>
    </Layout>
  );
}
