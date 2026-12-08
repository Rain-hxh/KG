/**
 * 模块名称：ACL 权限管理页面
 *
 * 职责：在 KnowledgeBase 或 Document 粒度搜索用户/角色/部门 principal，执行 retrieve grant 与 revoke。
 * 安全说明：前端不计算最终可访问范围，所有授权能力与资源归属均由后端再次校验。
 */

import { DeleteOutlined, ReloadOutlined, SearchOutlined } from "@ant-design/icons";
import { Button, Card, Input, Popconfirm, Radio, Select, Space, Table, Tabs, Tag, Typography, message } from "antd";
import { useEffect, useState } from "react";
import { getApiErrorMessage } from "../api/client";
import { aclApi, knowledgeApi } from "../api/services";
import { PageHeader } from "../components/PageHeader";
import type { ACLGrantRead, DocumentRead, KnowledgeBaseRead, PrincipalType } from "../types/api";

interface PrincipalOption { id: string; name: string; detail?: string; }

export function AclPage() {
  const [kbs, setKbs] = useState<KnowledgeBaseRead[]>([]);
  const [documents, setDocuments] = useState<DocumentRead[]>([]);
  const [kbId, setKbId] = useState<string>();
  const [documentId, setDocumentId] = useState<string>();
  const [resourceType, setResourceType] = useState<"knowledge_base" | "document">("document");
  const [principalType, setPrincipalType] = useState<PrincipalType>("USER");
  const [query, setQuery] = useState("");
  const [principals, setPrincipals] = useState<PrincipalOption[]>([]);
  const [grants, setGrants] = useState<ACLGrantRead[]>([]);
  const [messageApi, contextHolder] = message.useMessage();

  useEffect(() => {
    knowledgeApi.listKnowledgeBases().then((data) => {
      setKbs(data);
      if (data[0]) setKbId(data[0].id);
    }).catch((error) => messageApi.error(getApiErrorMessage(error)));
  }, []);

  useEffect(() => {
    if (!kbId) return;
    knowledgeApi.listDocuments(kbId).then((data) => {
      setDocuments(data);
      setDocumentId((current) => data.some((item) => item.id === current) ? current : data[0]?.id);
    }).catch((error) => messageApi.error(getApiErrorMessage(error)));
  }, [kbId]);

  const loadGrants = async () => {
    try {
      if (!kbId) return;
      if (resourceType === "knowledge_base") setGrants(await aclApi.listKbGrants(kbId));
      else if (documentId) setGrants(await aclApi.listDocumentGrants(documentId));
      else setGrants([]);
    } catch (error) { messageApi.error(getApiErrorMessage(error)); }
  };

  useEffect(() => { void loadGrants(); }, [resourceType, kbId, documentId]);

  const searchPrincipals = async () => {
    if (!kbId) return;
    try {
      if (principalType === "USER") {
        const data = await aclApi.searchUsers(kbId, query || undefined);
        setPrincipals(data.map((item) => ({ id: item.id, name: item.display_name, detail: item.email })));
      } else if (principalType === "ROLE") {
        const data = await aclApi.searchRoles(kbId, query || undefined);
        setPrincipals(data.map((item) => ({ id: item.id, name: item.name })));
      } else {
        const data = await aclApi.searchDepartments(kbId, query || undefined);
        setPrincipals(data.map((item) => ({ id: item.id, name: item.name })));
      }
    } catch (error) { messageApi.error(getApiErrorMessage(error)); }
  };

  const grant = async (principalId: string) => {
    try {
      if (!kbId) return;
      if (resourceType === "knowledge_base") await aclApi.grantKb(kbId, principalType, principalId);
      else if (documentId) await aclApi.grantDocument(documentId, principalType, principalId);
      else return;
      messageApi.success("授权成功");
      await loadGrants();
    } catch (error) { messageApi.error(getApiErrorMessage(error)); }
  };

  const revoke = async (grantId: string) => {
    try {
      if (!kbId) return;
      if (resourceType === "knowledge_base") await aclApi.revokeKb(kbId, grantId);
      else if (documentId) await aclApi.revokeDocument(documentId, grantId);
      else return;
      messageApi.success("权限已撤销");
      await loadGrants();
    } catch (error) { messageApi.error(getApiErrorMessage(error)); }
  };

  return (
    <>
      {contextHolder}
      <PageHeader title="ACL 权限" description="为用户、角色或部门授予/撤销 KnowledgeBase 或 Document 的检索权限。" />
      <Card bordered={false} className="section-card">
        <Space wrap size="middle">
          <span>知识库</span>
          <Select style={{ minWidth: 260 }} value={kbId} options={kbs.map((item) => ({ value: item.id, label: item.name }))} onChange={setKbId} />
          <span>授权粒度</span>
          <Radio.Group value={resourceType} onChange={(event) => setResourceType(event.target.value)}>
            <Radio.Button value="knowledge_base">知识库</Radio.Button>
            <Radio.Button value="document">文档</Radio.Button>
          </Radio.Group>
          {resourceType === "document" ? (
            <Select style={{ minWidth: 260 }} value={documentId} placeholder="请选择文档" options={documents.map((item) => ({ value: item.id, label: item.title }))} onChange={setDocumentId} />
          ) : null}
          <Button icon={<ReloadOutlined />} onClick={() => void loadGrants()}>刷新授权</Button>
        </Space>
      </Card>

      <Card bordered={false} title="当前授权" className="section-card">
        <Table
          rowKey="id"
          dataSource={grants}
          columns={[
            { title: "对象", dataIndex: "principal_name" },
            { title: "详情", dataIndex: "principal_detail", render: (v) => v || "—" },
            { title: "类型", dataIndex: "principal_type", render: (v) => <Tag>{v}</Tag> },
            { title: "权限", dataIndex: "permission_code" },
            {
              title: "操作",
              render: (_, row: ACLGrantRead) => (
                <Popconfirm title="确认撤销此检索权限？" onConfirm={() => void revoke(row.id)}>
                  <Button danger size="small" icon={<DeleteOutlined />}>撤销</Button>
                </Popconfirm>
              ),
            },
          ]}
        />
      </Card>

      <Card bordered={false} title="新增授权" className="section-card">
        <Tabs
          activeKey={principalType}
          onChange={(key) => { setPrincipalType(key as PrincipalType); setPrincipals([]); }}
          items={[
            { key: "USER", label: "用户" },
            { key: "ROLE", label: "角色" },
            { key: "DEPARTMENT", label: "部门" },
          ]}
        />
        <Space.Compact block>
          <Input value={query} onChange={(event) => setQuery(event.target.value)} onPressEnter={() => void searchPrincipals()} placeholder="输入名称或邮箱；留空可列出前 20 个" />
          <Button type="primary" icon={<SearchOutlined />} onClick={() => void searchPrincipals()}>搜索</Button>
        </Space.Compact>
        <div className="principal-list">
          {principals.map((item) => (
            <div className="principal-row" key={item.id}>
              <div>
                <Typography.Text strong>{item.name}</Typography.Text>
                {item.detail ? <Typography.Text type="secondary" className="principal-detail">{item.detail}</Typography.Text> : null}
              </div>
              <Button type="primary" size="small" onClick={() => void grant(item.id)}>授权</Button>
            </div>
          ))}
        </div>
      </Card>
    </>
  );
}
