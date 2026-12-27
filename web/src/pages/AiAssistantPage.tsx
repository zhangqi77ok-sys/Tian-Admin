import React from 'react';
import { Sparkles } from 'lucide-react';
import { AiChatPanel } from '../components/ai/AiChatPanel';

/**
 * 面向普通用户的专属「AI 智能助手」页面（与管理员后台「AI 智能中枢」彻底分离）。
 */
export const AiAssistantPage: React.FC = () => {
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-[#1677ff] to-[#722ed1] text-white shadow-sm">
            <Sparkles className="h-4 w-4" />
          </div>
          <div>
            <h1 className="text-[16px] font-semibold tracking-tight text-slate-900">AI 智能助手</h1>
            <p className="text-[11px] text-slate-500">
              对话自动持久化，支持图文理解、主从多智能体协作与企业知识库检索
            </p>
          </div>
        </div>
      </div>

      <AiChatPanel />
    </div>
  );
};
