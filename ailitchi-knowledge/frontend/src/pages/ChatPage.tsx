/**
 * 模块名称：知识问答页面
 *
 * 职责：选择知识库/指定文档后调用非流式 RAG Chat API，展示回答和服务端 citations。
 */

import { SendOutlined } from "@ant-design/icons";
import { Alert, Button, Card, Empty, Input, Select, Space, Spin, Switch, Tag, Typography, message } from "antd";
import { useEffect, useRef, useState } from "react";
import { getApiErrorMessage } from "../api/client";
import { chatApi, knowledgeApi } from "../api/services";
import { PageHeader } from "../components/PageHeader";
import { useAuthStore } from "../store/auth";
import type { ChatCitationRead, ChatMessage, DocumentRead, KnowledgeBaseRead } from "../types/api";

interface ChatTurn {
  question: string;
  answer: string;
  citations: ChatCitationRead[];
  noContext: boolean;
}

interface CachedChatState {
  messages?: ChatTurn[];
  selectedKnowledgeBaseId?: string;
  selectedDocumentIds?: string[];
}

const getChatCacheKey = (userId: string) => `ailitchi-chat:${userId}`;

export function ChatPage() {
  const currentUser = useAuthStore((state) => state.user);
  const [kbs, setKbs] = useState<KnowledgeBaseRead[]>([]);
  const [documents, setDocuments] = useState<DocumentRead[]>([]);
  const [kbId, setKbId] = useState<string>();
  const [documentIds, setDocumentIds] = useState<string[]>([]);
  const [question, setQuestion] = useState("");
  const [pendingQuestion, setPendingQuestion] = useState<string>();
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [loading, setLoading] = useState(false);
  const [thinkingEnabled, setThinkingEnabled] = useState(false);
  const [streamingAnswer, setStreamingAnswer] = useState("");
  const [streamingCitations, setStreamingCitations] = useState<ChatCitationRead[]>([]);
  const [streamingStatus, setStreamingStatus] = useState<string>();
  const [, setStreamingFinishReason] = useState<"stop" | "no_context">();
  const [expandedCitationGroups, setExpandedCitationGroups] = useState<Record<string, boolean>>({});
  const [cacheRestored, setCacheRestored] = useState(false);
  const skipNextCacheWriteRef = useRef(false);
  const [messageApi, contextHolder] = message.useMessage();
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setCacheRestored(false);
    setTurns([]);
    setKbId(undefined);
    setDocumentIds([]);

    if (!currentUser?.id) return;

    const cacheKey = getChatCacheKey(currentUser.id);
    const raw = sessionStorage.getItem(cacheKey);
    if (!raw) {
      setCacheRestored(true);
      return;
    }

    try {
      const cached = JSON.parse(raw) as CachedChatState;
      setTurns(Array.isArray(cached.messages) ? cached.messages : []);
      setKbId(
        typeof cached.selectedKnowledgeBaseId === "string"
          ? cached.selectedKnowledgeBaseId
          : undefined,
      );
      setDocumentIds(
        Array.isArray(cached.selectedDocumentIds)
          ? cached.selectedDocumentIds.filter((id): id is string => typeof id === "string")
          : [],
      );
    } catch {
      sessionStorage.removeItem(cacheKey);
    } finally {
      setCacheRestored(true);
    }
  }, [currentUser?.id]);

  useEffect(() => {
    if (!currentUser?.id || !cacheRestored) return;

    if (skipNextCacheWriteRef.current) {
      skipNextCacheWriteRef.current = false;
      return;
    }

    sessionStorage.setItem(
      getChatCacheKey(currentUser.id),
      JSON.stringify({
        messages: turns,
        selectedKnowledgeBaseId: kbId,
        selectedDocumentIds: documentIds,
      } satisfies CachedChatState),
    );
  }, [cacheRestored, currentUser?.id, documentIds, kbId, turns]);

  useEffect(() => {
    if (!cacheRestored) return;

    knowledgeApi.listKnowledgeBases().then((data) => {
      const active = data.filter((item) => item.status !== "deleted");
      setKbs(active);
      setKbId((current) => {
        if (current && active.some((item) => item.id === current)) return current;
        return active[0]?.id;
      });
    }).catch((error) => messageApi.error(getApiErrorMessage(error)));
  }, [cacheRestored, messageApi]);

  useEffect(() => {
    if (!cacheRestored) return;
    if (!kbId) {
      setDocuments([]);
      setDocumentIds([]);
      return;
    }

    knowledgeApi.listDocuments(kbId).then((data) => {
      const active = data.filter((item) => item.status !== "deleted");
      setDocuments(active);
      setDocumentIds((current) => current.filter((id) => active.some((item) => item.id === id)));
    }).catch((error) => messageApi.error(getApiErrorMessage(error)));
  }, [cacheRestored, kbId, messageApi]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [turns, pendingQuestion, loading, streamingAnswer, streamingStatus]);

  const clearConversation = () => {
    setTurns([]);
    setPendingQuestion(undefined);
    setQuestion("");
    setDocumentIds([]);
    setStreamingAnswer("");
    setStreamingCitations([]);
    setStreamingStatus(undefined);
    setStreamingFinishReason(undefined);
    setExpandedCitationGroups({});

    if (currentUser?.id) {
      skipNextCacheWriteRef.current = true;
      sessionStorage.removeItem(getChatCacheKey(currentUser.id));
    }
  };

  const renderCitations = (citations: ChatCitationRead[], groupKey: string) => {
    if (citations.length === 0) return null;

    const expanded = !!expandedCitationGroups[groupKey];
    const visibleCitations = expanded ? citations : citations.slice(0, 3);

    return (
      <div className="citation-list">
        <Typography.Text strong>引用</Typography.Text>
        {visibleCitations.map((citation) => (
          <Card size="small" key={citation.id} className="citation-card">
            <Space wrap>
              <Tag>{citation.document_name}</Tag>
              {citation.page_number ? <Tag>第 {citation.page_number} 页</Tag> : null}
            </Space>
            <Typography.Paragraph
              type="secondary"
              ellipsis={{ rows: 3, expandable: true, symbol: "展开" }}
              className="citation-excerpt"
            >
              {citation.excerpt}
            </Typography.Paragraph>
          </Card>
        ))}
        {citations.length > 3 ? (
          <Button
            type="link"
            size="small"
            onClick={() => {
              setExpandedCitationGroups((current) => ({
                ...current,
                [groupKey]: !current[groupKey],
              }));
            }}
          >
            {expanded ? "收起引用" : `展开其余 ${citations.length - 3} 条`}
          </Button>
        ) : null}
      </div>
    );
  };

  const ask = async () => {
    const trimmed = question.trim();
    if (!kbId || !trimmed || loading) return;

    const history: ChatMessage[] = turns.flatMap((turn) => [
      { role: "user" as const, content: turn.question },
      { role: "assistant" as const, content: turn.answer },
    ]);

    setQuestion("");
    setPendingQuestion(trimmed);
    setLoading(true);
    setStreamingAnswer("");
    setStreamingCitations([]);
    setStreamingFinishReason(undefined);
    setStreamingStatus("正在检索知识库…");

    try {
      let accumulatedAnswer = "";
      let accumulatedCitations: ChatCitationRead[] = [];
      let finishReason: "stop" | "no_context" = "stop";

      await chatApi.stream(
        kbId,
        [...history, { role: "user", content: trimmed }],
        documentIds.length > 0 ? documentIds : undefined,
        {
          onMeta: () => {
            setStreamingStatus("正在检索知识库…");
          },
          onSources: (data) => {
            accumulatedCitations = data.citations;
            setStreamingCitations(data.citations);
            setStreamingStatus(
              data.citations.length > 0
                ? `已找到 ${data.citations.length} 条相关资料，正在分析并生成回答…`
                : "未检索到可用资料，正在确认结果…",
            );
          },
          onDelta: (data) => {
            accumulatedAnswer += data.text;
            setStreamingStatus("正在生成回答…");
            setStreamingAnswer((current) => current + data.text);
          },
          onDone: (data) => {
            finishReason = data.finish_reason;
            setStreamingFinishReason(data.finish_reason);
          },
        },
        thinkingEnabled,
      );
      setTurns((current) => [...current, {
        question: trimmed,
        answer: accumulatedAnswer,
        citations: accumulatedCitations,
        noContext: finishReason === "no_context",
      }]);
      setPendingQuestion(undefined);
      setStreamingAnswer("");
      setStreamingCitations([]);
      setStreamingStatus(undefined);
      setStreamingFinishReason(undefined);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : getApiErrorMessage(error));
      setQuestion(trimmed);
      setPendingQuestion(undefined);
      setStreamingAnswer("");
      setStreamingCitations([]);
      setStreamingStatus(undefined);
      setStreamingFinishReason(undefined);
    } finally {
      setLoading(false);
    }
  };

  return (
    <>
      {contextHolder}
      <PageHeader title="知识问答" description="只会检索当前账号被授权访问的资料；可进一步指定当前知识库中的文件。" />
      <Card bordered={false} className="chat-card">
        <div className="chat-toolbar">
          <span>知识库</span>
          <Select
            style={{ minWidth: 240 }}
            value={kbId}
            placeholder="请选择知识库"
            options={kbs.map((item) => ({ value: item.id, label: item.name }))}
            onChange={(value) => {
              setKbId(value);
              setTurns([]);
              setPendingQuestion(undefined);
              setDocumentIds([]);
            }}
          />
          <span>检索文件</span>
          <Select
            mode="multiple"
            allowClear
            maxTagCount="responsive"
            style={{ minWidth: 320 }}
            value={documentIds}
            placeholder="全部已授权文件"
            options={documents.map((item) => ({ value: item.id, label: item.title }))}
            onChange={setDocumentIds}
          />
          <Space>
            <span>深度思考</span>
            <Switch
              checked={thinkingEnabled}
              onChange={setThinkingEnabled}
              disabled={loading}
              checkedChildren="开启"
              unCheckedChildren="快速"
            />
          </Space>
          <Button
            onClick={clearConversation}
            disabled={turns.length === 0 && !pendingQuestion}
          >
            清空对话
          </Button>
        </div>
        <div className="chat-history">
          {turns.length === 0 && !loading && !pendingQuestion ? <Empty description="选择知识库后开始提问" /> : null}
          {turns.map((turn, index) => (
            <div className="chat-turn" key={`${index}-${turn.question}`}>
              <div className="user-bubble">{turn.question}</div>
              <div className="assistant-bubble">
                {turn.noContext ? (
                  <Alert
                    type="info"
                    showIcon
                    message="未找到你有权限访问的相关资料"
                    description={turn.answer}
                  />
                ) : (
                  <Typography.Paragraph className="answer-text">{turn.answer}</Typography.Paragraph>
                )}
                {renderCitations(turn.citations, `turn-${index}`)}
              </div>
            </div>
          ))}
          {pendingQuestion ? <div className="user-bubble">{pendingQuestion}</div> : null}
          {loading ? (
            <div className="assistant-bubble">
              {streamingStatus ? (
                <div>
                  <Spin size="small" /> <span>{streamingStatus}</span>
                </div>
              ) : null}
              {streamingAnswer ? (
                <Typography.Paragraph className="answer-text">{streamingAnswer}</Typography.Paragraph>
              ) : null}
              {renderCitations(streamingCitations, "streaming")}
            </div>
          ) : null}
          <div ref={bottomRef} />
        </div>
        <div className="chat-input-row">
          <Input.TextArea
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            autoSize={{ minRows: 2, maxRows: 5 }}
            placeholder="输入关于已授权资料的问题。Ctrl + Enter 发送。"
            onKeyDown={(event) => {
              if (event.ctrlKey && event.key === "Enter") {
                event.preventDefault();
                void ask();
              }
            }}
          />
          <Button
            type="primary"
            icon={<SendOutlined />}
            disabled={!kbId || !question.trim() || loading}
            onClick={() => void ask()}
          >
            提问
          </Button>
        </div>
      </Card>
    </>
  );
}
