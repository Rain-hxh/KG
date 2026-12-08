import { DeleteOutlined, InboxOutlined, PlusOutlined, ReloadOutlined } from "@ant-design/icons";
import { Alert, Button, Card, Form, Input, Modal, Popconfirm, Select, Space, Table, Tag, Upload, message } from "antd";
import type { UploadFile } from "antd";
import { useEffect, useMemo, useState } from "react";
import { getApiErrorMessage } from "../api/client";
import { knowledgeApi } from "../api/services";
import { PageHeader } from "../components/PageHeader";
import { useAuthStore } from "../store/auth";
import type { DocumentRead, DocumentVersionRead, KnowledgeBaseRead } from "../types/api";

function titleFromFilename(name: string) {
  return name.replace(/\.[^.]+$/, "") || name;
}

export function DocumentsPage() {
  const currentUser = useAuthStore((state) => state.user);
  const [kbs, setKbs] = useState<KnowledgeBaseRead[]>([]);
  const [kbId, setKbId] = useState<string>();
  const [documents, setDocuments] = useState<DocumentRead[]>([]);
  const [selectedDocument, setSelectedDocument] = useState<DocumentRead>();
  const [versions, setVersions] = useState<DocumentVersionRead[]>([]);
  const [loading, setLoading] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [createFiles, setCreateFiles] = useState<UploadFile[]>([]);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [uploadFiles, setUploadFiles] = useState<UploadFile[]>([]);
  const [syncNote, setSyncNote] = useState<string>();
  const [form] = Form.useForm();
  const [messageApi, contextHolder] = message.useMessage();

  const loadKbs = async () => {
    try { const data = await knowledgeApi.listKnowledgeBases(); setKbs(data); if (!kbId && data[0]) setKbId(data[0].id); }
    catch (error) { messageApi.error(getApiErrorMessage(error)); }
  };
  const loadDocuments = async (targetKbId?: string) => {
    if (!targetKbId) return;
    setLoading(true);
    try {
      const data = await knowledgeApi.listDocuments(targetKbId);
      setDocuments(data);
      if (selectedDocument && !data.some((item) => item.id === selectedDocument.id)) { setSelectedDocument(undefined); setVersions([]); }
    } catch (error) { messageApi.error(getApiErrorMessage(error)); }
    finally { setLoading(false); }
  };
  const loadVersions = async (document: DocumentRead) => {
    try { setSelectedDocument(document); setVersions(await knowledgeApi.listVersions(document.id)); }
    catch (error) { messageApi.error(getApiErrorMessage(error)); }
  };

  useEffect(() => { void loadKbs(); }, []);
  useEffect(() => { void loadDocuments(kbId); }, [kbId]);
  const selectedKb = useMemo(() => kbs.find((item) => item.id === kbId), [kbs, kbId]);
  const canManageSelectedKb = Boolean(currentUser?.is_superuser || selectedKb?.owner_user_id === currentUser?.id);
  const canManageDocument = (document: DocumentRead) => Boolean(
    canManageSelectedKb
    || document.created_by === currentUser?.id
    || document.owner_user_id === currentUser?.id
  );

  const createAndUpload = async (values: { title: string; description?: string }) => {
    const file = createFiles[0]?.originFileObj;
    if (!kbId || !file) { messageApi.warning("请先选择一个文件"); return; }
    setLoading(true);
    try {
      const document = await knowledgeApi.createDocument({ knowledge_base_id: kbId, title: values.title.trim(), description: values.description?.trim() || null, source_type: "upload", visibility: "private", metadata: {} });
      const version = await knowledgeApi.createVersion(document.id, file);
      await knowledgeApi.uploadVersion(document.id, version.id, file);
      messageApi.success("文档已创建并上传");
      setCreateOpen(false); setCreateFiles([]); form.resetFields();
      await loadDocuments(kbId);
    } catch (error) { messageApi.error(getApiErrorMessage(error)); }
    finally { setLoading(false); }
  };

  return (
    <>
      {contextHolder}
      <PageHeader title="文档管理" description="直接上传文件即可创建文档；文件名会自动作为默认标题。" />
      <Card bordered={false} className="section-card">
        <Space wrap><span>知识库：</span><Select style={{ minWidth: 280 }} value={kbId} placeholder="请选择知识库" options={kbs.map((item) => ({ value: item.id, label: item.name }))} onChange={setKbId} /><Button icon={<ReloadOutlined />} onClick={() => void loadDocuments(kbId)}>刷新文档</Button><Button type="primary" icon={<PlusOutlined />} disabled={!kbId} onClick={() => setCreateOpen(true)}>上传文档</Button></Space>
      </Card>

      <Card bordered={false} title={selectedKb ? `${selectedKb.name} · 文档` : "文档"} className="section-card">
        <Table rowKey="id" loading={loading} dataSource={documents} columns={[
          { title: "标题", dataIndex: "title" },
          { title: "状态", dataIndex: "status", render: (v) => <Tag>{v}</Tag> },
          { title: "当前版本", dataIndex: "current_version_id", render: (v) => v ? `${v.slice(0, 8)}…` : "—" },
          { title: "操作", render: (_, row: DocumentRead) => <Space><Button size="small" onClick={() => void loadVersions(row)}>版本</Button>{canManageDocument(row) ? <Button size="small" type="primary" onClick={() => { setSelectedDocument(row); setUploadOpen(true); }}>上传新版本</Button> : null}{canManageDocument(row) ? <Popconfirm title={`确认删除文档「${row.title}」？`} description="当前后端为软删除；历史版本保留。" okText="删除" cancelText="取消" onConfirm={async () => { try { await knowledgeApi.deleteDocument(row.id); messageApi.success("文档已删除"); if (selectedDocument?.id === row.id) { setSelectedDocument(undefined); setVersions([]); } await loadDocuments(kbId); } catch (error) { messageApi.error(getApiErrorMessage(error)); } }}><Button danger size="small" icon={<DeleteOutlined />}>删除</Button></Popconfirm> : null}</Space> },
        ]} />
      </Card>

      {selectedDocument ? <Card bordered={false} title={`${selectedDocument.title} · 版本`} className="section-card">
        {syncNote ? <Alert message={syncNote} type="info" showIcon closable onClose={() => setSyncNote(undefined)} className="inline-alert" /> : null}
        <Table rowKey="id" dataSource={versions} columns={[
          { title: "版本", dataIndex: "version_no", render: (v) => `v${v}` }, { title: "文件名", dataIndex: "filename" },
          { title: "文件状态", dataIndex: "file_status", render: (v) => <Tag>{v}</Tag> }, { title: "索引状态", dataIndex: "index_status", render: (v) => <Tag color={v === "completed" ? "green" : v === "failed" ? "red" : "blue"}>{v}</Tag> },
          { title: "激活", dataIndex: "is_active", render: (v) => v ? <Tag color="green">当前</Tag> : "—" },
          { title: "操作", render: (_, row: DocumentVersionRead) => <Space><Button size="small" onClick={async () => { try { const status = await knowledgeApi.getSyncStatus(selectedDocument.id, row.id); setSyncNote(`文件：${status.file_status}；索引：${status.index_status}；OGX：${status.ogx_status || "—"}${status.error_message ? `；错误：${status.error_message}` : ""}`); await loadVersions(selectedDocument); } catch (error) { messageApi.error(getApiErrorMessage(error)); } }}>同步状态</Button>{!row.is_active && canManageDocument(selectedDocument) ? <Button size="small" onClick={async () => { try { await knowledgeApi.activateVersion(selectedDocument.id, row.id); messageApi.success("版本已激活"); await loadVersions(selectedDocument); } catch (error) { messageApi.error(getApiErrorMessage(error)); } }}>激活</Button> : null}</Space> },
        ]} />
      </Card> : null}

      <Modal title="上传文档" open={createOpen} okText="创建并上传" cancelText="取消" confirmLoading={loading} onCancel={() => { setCreateOpen(false); setCreateFiles([]); form.resetFields(); }} onOk={() => form.submit()}>
        <Form form={form} layout="vertical" onFinish={createAndUpload}>
          <Form.Item label="文件" required><Upload.Dragger beforeUpload={() => false} maxCount={1} fileList={createFiles} onChange={({ fileList }) => { const next = fileList.slice(-1); setCreateFiles(next); const file = next[0]?.originFileObj; if (file) form.setFieldValue("title", titleFromFilename(file.name)); }}><p className="ant-upload-drag-icon"><InboxOutlined /></p><p>点击或拖拽一个文件到此处</p></Upload.Dragger></Form.Item>
          <Form.Item name="title" label="文档名称" rules={[{ required: true, message: "请输入文档名称" }]}><Input /></Form.Item>
          <Form.Item name="description" label="描述（可选）"><Input.TextArea rows={3} /></Form.Item>
        </Form>
      </Modal>

      <Modal title={`上传新版本${selectedDocument ? ` · ${selectedDocument.title}` : ""}`} open={uploadOpen} okText="创建版本并上传" cancelText="取消" confirmLoading={loading} onCancel={() => { setUploadOpen(false); setUploadFiles([]); }} onOk={async () => {
        const file = uploadFiles[0]?.originFileObj; if (!selectedDocument || !file) { messageApi.warning("请先选择一个文件"); return; }
        setLoading(true); try { const version = await knowledgeApi.createVersion(selectedDocument.id, file); const uploaded = await knowledgeApi.uploadVersion(selectedDocument.id, version.id, file); messageApi.success(uploaded.error_code ? "上传请求已接受，请稍后检查同步状态" : "文件上传成功"); setUploadOpen(false); setUploadFiles([]); await loadVersions(selectedDocument); await loadDocuments(kbId); } catch (error) { messageApi.error(getApiErrorMessage(error)); } finally { setLoading(false); }
      }}><Upload.Dragger beforeUpload={() => false} maxCount={1} fileList={uploadFiles} onChange={({ fileList }) => setUploadFiles(fileList.slice(-1))}><p className="ant-upload-drag-icon"><InboxOutlined /></p><p>点击或拖拽一个文件到此处</p><p className="ant-upload-hint">作为当前文档的新版本上传。</p></Upload.Dragger></Modal>
    </>
  );
}
