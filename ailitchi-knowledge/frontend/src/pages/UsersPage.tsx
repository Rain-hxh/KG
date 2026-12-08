import { DeleteOutlined, EyeOutlined, PlusOutlined, SearchOutlined } from "@ant-design/icons";
import { Button, Card, Form, Input, Modal, Popconfirm, Space, Table, Tag, Typography, message } from "antd";
import { useEffect, useState } from "react";
import { getApiErrorMessage } from "../api/client";
import { userApi } from "../api/services";
import { PageHeader } from "../components/PageHeader";
import { useAuthStore } from "../store/auth";
import type { UserRead, UserResourceAccessRead } from "../types/api";

export function UsersPage() {
  const currentUser = useAuthStore((state) => state.user);
  const [users, setUsers] = useState<UserRead[]>([]);
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [accessOpen, setAccessOpen] = useState(false);
  const [accessUser, setAccessUser] = useState<UserRead>();
  const [access, setAccess] = useState<UserResourceAccessRead[]>([]);
  const [form] = Form.useForm();
  const [messageApi, contextHolder] = message.useMessage();

  const load = async (q?: string) => { try { setUsers(await userApi.list(q)); } catch (error) { messageApi.error(getApiErrorMessage(error)); } };
  useEffect(() => { void load(); }, []);

  const showAccess = async (user: UserRead) => {
    try { setAccessUser(user); setAccess(await userApi.resourceAccess(user.id)); setAccessOpen(true); }
    catch (error) { messageApi.error(getApiErrorMessage(error)); }
  };

  return <>
    {contextHolder}
    <PageHeader title="员工账号" description="创建、查看资料权限并管理当前租户员工账号。" extra={<Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)}>创建员工</Button>} />
    <Card bordered={false}>
      <Space.Compact block className="table-search"><Input value={query} onChange={(e) => setQuery(e.target.value)} onPressEnter={() => void load(query)} placeholder="按邮箱或显示名搜索" /><Button icon={<SearchOutlined />} onClick={() => void load(query)}>搜索</Button></Space.Compact>
      <Table rowKey="id" dataSource={users} columns={[
        { title: "姓名", dataIndex: "display_name" }, { title: "邮箱", dataIndex: "email" },
        { title: "状态", dataIndex: "is_active", render: (v) => <Tag color={v ? "green" : "red"}>{v ? "启用" : "停用"}</Tag> },
        { title: "超级管理员", dataIndex: "is_superuser", render: (v) => v ? <Tag color="gold">是</Tag> : "否" },
        { title: "资料权限", render: (_, row: UserRead) => <Button size="small" icon={<EyeOutlined />} onClick={() => void showAccess(row)}>查看</Button> },
        { title: "操作", render: (_, row: UserRead) => row.id === currentUser?.id || row.is_superuser ? "—" : <Popconfirm title={`确认删除员工「${row.display_name}」？`} description="删除后，该员工账号及其个人授权将被永久删除，无法恢复。该员工曾创建的知识库和文档将保留。" okText="删除" cancelText="取消" onConfirm={async () => { try { await userApi.remove(row.id); messageApi.success("员工账号已删除"); await load(query); } catch (error) { messageApi.error(getApiErrorMessage(error)); } }}><Button danger size="small" icon={<DeleteOutlined />}>删除</Button></Popconfirm> },
      ]} />
    </Card>
    <Modal title="创建员工" open={open} okText="创建" cancelText="取消" onCancel={() => setOpen(false)} onOk={() => form.submit()}><Form form={form} layout="vertical" onFinish={async (values) => { try { await userApi.create(values); messageApi.success("员工账号创建成功"); setOpen(false); form.resetFields(); await load(); } catch (error) { messageApi.error(getApiErrorMessage(error)); } }}><Form.Item name="email" label="邮箱" rules={[{ required: true, message: "请输入邮箱" }]}><Input maxLength={255} /></Form.Item><Form.Item name="display_name" label="显示名" rules={[{ required: true, message: "请输入显示名" }]}><Input maxLength={255} /></Form.Item><Form.Item name="initial_password" label="初始密码" extra="至少 12 个字符，最多 128 个字符。" rules={[{ required: true }, { min: 12, message: "密码至少 12 个字符" }, { max: 128, message: "密码最多 128 个字符" }]}><Input.Password /></Form.Item></Form></Modal>
    <Modal title={`${accessUser?.display_name || "员工"} · 资料权限`} open={accessOpen} footer={null} onCancel={() => setAccessOpen(false)}>
      {access.length === 0 ? <Typography.Text type="secondary">暂无知识库或文档检索授权。</Typography.Text> : access.map((item) => <Card size="small" key={item.knowledge_base_id} title={item.knowledge_base_name} style={{ marginBottom: 12 }}>{item.all_documents ? <Tag color="green">整个知识库</Tag> : <Space wrap>{item.documents.map((doc) => <Tag key={doc.id}>{doc.title}</Tag>)}</Space>}</Card>)}
    </Modal>
  </>;
}
