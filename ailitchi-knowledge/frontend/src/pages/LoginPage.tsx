/**
 * 模块名称：登录页面
 *
 * 职责：收集租户 slug、邮箱和密码，调用后端登录接口并在成功后加载 /auth/me。
 * 安全说明：页面不解析 JWT 权限，不接收 tenant_id；租户边界使用后端要求的 tenant_slug。
 */

import { Button, Card, Form, Input, Typography, message } from "antd";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { getApiErrorMessage } from "../api/client";
import { useAuthStore } from "../store/auth";
import type { LoginRequest } from "../types/api";

export function LoginPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const user = useAuthStore((state) => state.user);
  const login = useAuthStore((state) => state.login);
  const [form] = Form.useForm<LoginRequest>();
  const [messageApi, contextHolder] = message.useMessage();

  if (user) return <Navigate to="/chat" replace />;

  const from = (location.state as { from?: string } | null)?.from || "/chat";

  return (
    <div className="login-page">
      {contextHolder}
      <Card className="login-card" bordered={false}>
        <div className="login-brand-mark">荔</div>
        <Typography.Title level={2}>Ailitchi Knowledge</Typography.Title>
        <Typography.Paragraph type="secondary">
          公司内网知识库 Pilot，请使用管理员提供的租户、邮箱和密码登录。
        </Typography.Paragraph>
        <Form
          form={form}
          layout="vertical"
          initialValues={{ tenant_slug: "default" }}
          onFinish={async (values) => {
            try {
              await login(values);
              navigate(from, { replace: true });
            } catch (error) {
              messageApi.error(getApiErrorMessage(error));
            }
          }}
        >
          <Form.Item label="租户" name="tenant_slug" rules={[{ required: true, message: "请输入租户 slug" }]}>
            <Input autoComplete="organization" placeholder="例如：default" />
          </Form.Item>
          <Form.Item label="邮箱" name="email" rules={[{ required: true, message: "请输入邮箱" }]}>
            <Input autoComplete="username" placeholder="name@example.com" />
          </Form.Item>
          <Form.Item label="密码" name="password" rules={[{ required: true, message: "请输入密码" }]}>
            <Input.Password autoComplete="current-password" />
          </Form.Item>
          <Button type="primary" htmlType="submit" block size="large">
            登录
          </Button>
        </Form>
      </Card>
    </div>
  );
}
