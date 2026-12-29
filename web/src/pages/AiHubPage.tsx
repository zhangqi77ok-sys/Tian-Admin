import React, { useState } from 'react';
import { BookOpen, Bot, Database, FileCode2, History, Settings2, Wrench } from 'lucide-react';
import { AiAgentsPanel } from '../components/ai/AiAgentsPanel';
import { AiFormGenPanel } from '../components/ai/AiFormGenPanel';
import { AiHistoryPanel } from '../components/ai/AiHistoryPanel';
import { AiKnowledgePanel } from '../components/ai/AiKnowledgePanel';
import { AiOntologyPanel } from '../components/ai/AiOntologyPanel';
import { AiProviderPanel } from '../components/ai/AiProviderPanel';
import { AiToolsPanel } from '../components/ai/AiToolsPanel';

/**
 * 管理员专属「AI 智能中枢」配置台（模型渠道 / 工具与 Skill·MCP / 知识库 / Ontology·NL2DSL / 表单生成 / 对话历史）。
 * 普通用户对话请使用独立菜单「AI 智能助手」。
 */
export const AiHubPage: React.FC = () => {
  const [tab, setTab] = useState<'providers' | 'agents' | 'tools' | 'rag' | 'ontology' | 'formgen' | 'history'>('providers');

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-4">
          <h1 className="text-[16px] font-semibold tracking-tight text-slate-900">AI 智能中枢（管理台）</h1>
          <div className="tian-segmented" role="tablist">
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
              data-active={tab === 'agents'}
              className="tian-seg-btn"
              onClick={() => setTab('agents')}
            >
              <Bot className="mr-1 inline h-3.5 w-3.5" />
              专家 Agent
            </button>
            <button
              type="button"
              role="tab"
              data-active={tab === 'tools'}
              className="tian-seg-btn"
              onClick={() => setTab('tools')}
            >
              <Wrench className="mr-1 inline h-3.5 w-3.5" />
              工具管理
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
              data-active={tab === 'ontology'}
              className="tian-seg-btn"
              onClick={() => setTab('ontology')}
            >
              <Database className="mr-1 inline h-3.5 w-3.5" />
              数据本体/NL2DSL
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
            <button
              type="button"
              role="tab"
              data-active={tab === 'history'}
              className="tian-seg-btn"
              onClick={() => setTab('history')}
            >
              <History className="mr-1 inline h-3.5 w-3.5" />
              对话历史
            </button>
          </div>
        </div>
      </div>

      {tab === 'providers' && <AiProviderPanel />}
      {tab === 'agents' && <AiAgentsPanel />}
      {tab === 'tools' && <AiToolsPanel />}
      {tab === 'rag' && <AiKnowledgePanel />}
      {tab === 'ontology' && <AiOntologyPanel />}
      {tab === 'formgen' && <AiFormGenPanel />}
      {tab === 'history' && <AiHistoryPanel />}
    </div>
  );
};
