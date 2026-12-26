import React, { useState } from 'react';
import { BookOpen, Bot, FileCode2, Settings2 } from 'lucide-react';
import { AiChatPanel } from '../components/ai/AiChatPanel';
import { AiFormGenPanel } from '../components/ai/AiFormGenPanel';
import { AiKnowledgePanel } from '../components/ai/AiKnowledgePanel';
import { AiProviderPanel } from '../components/ai/AiProviderPanel';

/**
 * AI 智能中枢壳层（按组件插件化拆分）：
 * - 智能对话：12 步 Agent Harness 流式 SSE + 工具调用 + HITL 人工审批
 * - 模型渠道：OpenAI 兼容接口（DeepSeek/Qwen/Kimi/Ollama）+ 插件注册表自省
 * - 企业知识库：租户隔离文档切片台账（支持 .md / .txt 上传）
 * - 表单生成：自然语言生成 Schema 并一键入库动态表单引擎
 */
export const AiHubPage: React.FC = () => {
  const [tab, setTab] = useState<'chat' | 'providers' | 'rag' | 'formgen'>('chat');

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-4">
          <h1 className="text-[16px] font-semibold tracking-tight text-slate-900">AI 智能中枢</h1>
          <div className="tian-segmented" role="tablist">
            <button
              type="button"
              role="tab"
              data-active={tab === 'chat'}
              className="tian-seg-btn"
              onClick={() => setTab('chat')}
            >
              <Bot className="mr-1 inline h-3.5 w-3.5" />
              智能对话
            </button>
            <button
              type="button"
              role="tab"
              data-active={tab === 'providers'}
              className="tian-seg-btn"
              onClick={() => setTab('providers')}
            >
              <Settings2 className="mr-1 inline h-3.5 w-3.5" />
              模型渠道
            </button>
            <button
              type="button"
              role="tab"
              data-active={tab === 'rag'}
              className="tian-seg-btn"
              onClick={() => setTab('rag')}
            >
              <BookOpen className="mr-1 inline h-3.5 w-3.5" />
              企业知识库
            </button>
            <button
              type="button"
              role="tab"
              data-active={tab === 'formgen'}
              className="tian-seg-btn"
              onClick={() => setTab('formgen')}
            >
              <FileCode2 className="mr-1 inline h-3.5 w-3.5" />
              表单生成
            </button>
          </div>
        </div>
      </div>

      {tab === 'chat' && <AiChatPanel />}
      {tab === 'providers' && <AiProviderPanel />}
      {tab === 'rag' && <AiKnowledgePanel />}
      {tab === 'formgen' && <AiFormGenPanel />}
    </div>
  );
};
