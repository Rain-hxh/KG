import { DeleteOutlined, PlusOutlined, ReloadOutlined } from "@ant-design/icons";
import { Button, Card, Form, Input, Modal, Popconfirm, Select, Space, Table, Tag, message } from "antd";
import { useEffect, useState } from "react";
import { getApiErrorMessage } from "../api/client";
import { knowledgeApi } from "../api/services";
import { PageHeader } from "../components/PageHeader";
import { useAuthStore } from "../store/auth";
import type { KnowledgeBaseRead } from "../types/api";

const visibilityLabel: Record<string, string> = {
  private: "仅创建者可见",
  tenant_public: "企业内部可见",
  department: "指定部门可见",
  internal: "旧值 internal（待迁移）",
};

export function KnowledgeBasesPage() {
  const currentUser = useAuthStore((state) => state.user);
  const [items, setItems] = useState<KnowledgeBaseRead[]>([]);
  const [loading, setLoading] = useState(false);
  const [open, setOpen] = useState(false);
  const [form] = Form.useForm();
  const [messageApi, contextHolder] = message.useMessage();

  const load = async () => {
    setLoading(true);
    try { setItems(await knowledgeApi.listKnowledgeBases()); }
    catch (error) { messageApi.error(getApiErrorMessage(error)); }
    finally { setLoading(false); }
  };
  useEffect(() => { void load(); }, []);

  return (
    <>
      {contextHolder}
      <PageHeader title="知识库" description="创建和管理当前租户知识库。资料检索权限仍由 ACL 控制。" extra={<Space><Button icon={<ReloadOutlined />} onClick={() => void load()}>刷新</Button><Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)}>创建知识库</Button></Space>} />
      <Card bordered={false}>
        <Table rowKey="id" loading={loading} dataSource={items} pagination={{ pageSize: 10 }} columns={[
          { title: "名称", dataIndex: "name" },
          { title: "描述", dataIndex: "description", render: (v) => v || "—" },
          { title: "可见性", dataIndex: "visibility", render: (v) => <Tag>{visibilityLabel[v] || v}</Tag> },
          { title: "状态", dataIndex: "status", render: (v) => <Tag color={v === "active" ? "green" : "default"}>{v}</Tag> },
          { title: "创建时间", dataIndex: "created_at", render: (v) => new Date(v).toLocaleString() },
          { title: "操作", render: (_, row: KnowledgeBaseRead) => currentUser?.is_superuser || row.owner_user_id === currentUser?.id ? <Popconfirm title={`确认删除知识库「${row.name}」？`} description="当前后端为软删除，不会物理删除 OGX 文件/索引。" okText="删除" cancelText="取消" onConfirm={async () => { try { await knowledgeApi.deleteKnowledgeBase(row.id); messageApi.success("知识库已删除"); await load(); } catch (error) { messageApi.error(getApiErrorMessage(error)); } }}><Button danger size="small" icon={<DeleteOutlined />}>删除</Button></Popconfirm> : "—" },
        ]} />
      </Card>
      <Modal title="创建知识库" open={open} okText="创建" cancelText="取消" onCancel={() => setOpen(false)} onOk={() => form.submit()}>
        <Form form={form} layout="vertical" initialValues={{ visibility: "private" }} onFinish={async (values) => {
          try { await knowledgeApi.createKnowledgeBase({ ...values, metadata: {} }); messageApi.success("知识库创建成功"); setOpen(false); form.resetFields(); await load(); }
          catch (error) { messageApi.error(getApiErrorMessage(error)); }
        }}>
          <Form.Item name="name" label="名称" rules={[{ required: true, message: "请输入知识库名称" }]}><Input maxLength={120} /></Form.Item>
          <Form.Item name="description" label="描述（可选）"><Input.TextArea rows={3} /></Form.Item>
          <Form.Item name="visibility" label="可见性" extra="可见性用于资源展示语义；是否可检索仍以 ACL 授权为准。">
            <Select options={[{ value: "private", label: "仅创建者可见" }, { value: "tenant_public", label: "企业内部可见" }]} />
          </Form.Item>
        </Form>
      </Modal>
    </>
  );
}
