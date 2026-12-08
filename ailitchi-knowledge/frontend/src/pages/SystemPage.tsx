import { Card, Descriptions, Space, Tag, Typography, message } from "antd";
import { useEffect, useState } from "react";
import { getApiErrorMessage } from "../api/client";
import { userApi } from "../api/services";
import { PageHeader } from "../components/PageHeader";
import { useAuthStore } from "../store/auth";
import type { UserResourceAccessRead } from "../types/api";

export function SystemPage() {
  const user = useAuthStore((state) => state.user);
  const [access, setAccess] = useState<UserResourceAccessRead[]>([]);
  const [messageApi, contextHolder] = message.useMessage();
  useEffect(() => { if (user) userApi.resourceAccess(user.id).then(setAccess).catch((error) => messageApi.error(getApiErrorMessage(error))); }, [user?.id]);
  return <>
    {contextHolder}
    <PageHeader title="当前账号" description="当前身份以及后端 ACL 计算得到的有效资料检索权限。" />
    <Card bordered={false} className="section-card"><Descriptions column={1} bordered><Descriptions.Item label="用户 ID">{user?.id}</Descriptions.Item><Descriptions.Item label="Tenant ID">{user?.tenant_id}</Descriptions.Item><Descriptions.Item label="显示名">{user?.display_name}</Descriptions.Item><Descriptions.Item label="邮箱">{user?.email}</Descriptions.Item><Descriptions.Item label="状态">{user?.is_active ? <Tag color="green">启用</Tag> : <Tag color="red">停用</Tag>}</Descriptions.Item><Descriptions.Item label="超级管理员">{user?.is_superuser ? "是" : "否"}</Descriptions.Item></Descriptions></Card>
    <Card bordered={false} title="资料权限" className="section-card">
      {access.length === 0 ? <Typography.Text type="secondary">暂无知识库或文档检索授权。</Typography.Text> : <Space direction="vertical" style={{ width: "100%" }} size="middle">{access.map((item) => <div key={item.knowledge_base_id}><Typography.Text strong>{item.knowledge_base_name}</Typography.Text><div style={{ marginTop: 8 }}>{item.all_documents ? <Tag color="green">整个知识库</Tag> : <Space wrap>{item.documents.map((doc) => <Tag key={doc.id}>{doc.title}</Tag>)}</Space>}</div></div>)}</Space>}
    </Card>
  </>;
}
