import React, { useCallback, useEffect, useState } from 'react';
import { Plus, Trash2, Wrench } from 'lucide-react';
import { ModalDialog } from '../ModalDialog';
import { Button } from '../ui/Button';
import { StatusTag } from '../ui/StatusTag';
import { toast } from '../ui/Toast';
import { apiClient } from '../../lib/apiClient';

interface BuiltinTool {
  name: string;
  description: string;
  required_permission: string;
  risk_level: string;
  requires_hitl: boolean;
}

interface CustomTool extends BuiltinTool {
  method: string;
  url: string;
  input_schema?: Record<string, unknown>;
}

const RISK_ZH: Record<string, { label: string; tone: 'green' | 'blue' | 'orange' | 'red' }> = {
  LOW: { label: '低风险', tone: 'green' },
  MEDIUM: { label: '中风险', tone: 'blue' },
  HIGH: { label: '高风险（需审批）', tone: 'orange' },
  CRITICAL: { label: '极高危（强制审批）', tone: 'red' },
};

export const AiToolsPanel: React.FC = () => {
  const [allTools, setAllTools] = useState<BuiltinTool[]>([]);
  const [customTools, setCustomTools] = useState<CustomTool[]>([]);
  const [modalOpen, setModalOpen] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);

  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [method, setMethod] = useState<'GET' | 'POST'>('GET');
  const [url, setUrl] = useState('http://iot-service:8002/api/v1/iot/summary');
  const [permission, setPermission] = useState('*');
  const [riskLevel, setRiskLevel] = useState('LOW');
  const [requiresHitl, setRequiresHitl] = useState(false);
  const [schemaText, setSchemaText] = useState('{"type":"object","properties":{}}');

  const loadTools = useCallback(async () => {
    const [rRes, cRes] = await Promise.all([
      apiClient.request<{ tools: BuiltinTool[] }>('/ai-api/api/v1/ai/harness/registry'),
      apiClient.request<CustomTool[]>('/ai-api/api/v1/ai/tools/custom'),
    ]);
    setAllTools(rRes.data?.tools || []);
    setCustomTools(cRes.data || []);
  }, []);

  useEffect(() => {
    void loadTools();
  }, [loadTools]);

  const customNames = new Set(customTools.map((t) => t.name));

  const handleSave = async () => {
    if (!name.trim() || !description.trim() || !url.trim()) {
      toast.error('请填写工具编码、描述与接口地址');
      return;
    }
    let parsedSchema: Record<string, unknown> = { type: 'object', properties: {} };
    try {
      parsedSchema = JSON.parse(schemaText || '{}');
    } catch {
      toast.error('参数 JSON Schema 格式不正确');
      return;
    }
    setBusy('save');
    try {
      await apiClient.request('/ai-api/api/v1/ai/tools/custom', {
        method: 'POST',
        body: {
          name: name.trim(),
          description: description.trim(),
          method,
          url: url.trim(),
          required_permission: permission.trim() || '*',
          risk_level: riskLevel,
          requires_hitl: requiresHitl,
          input_schema: parsedSchema,
        },
      });
      setModalOpen(false);
      setName('');
      setDescription('');
      toast.success('自定义工具已注册，切回「智能对话」即可勾选调用');
      await loadTools();
    } finally {
      setBusy(null);
    }
  };

  const handleDelete = async (toolName: string) => {
    setBusy(`del-${toolName}`);
    try {
      await apiClient.request(`/ai-api/api/v1/ai/tools/custom/${encodeURIComponent(toolName)}`, {
        method: 'DELETE',
      });
      toast.success('已移除自定义工具');
      await loadTools();
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-4">
      <div className="ant-card overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 px-4 py-3">
          <div>
            <div className="flex items-center gap-2 text-[13px] font-semibold text-slate-900">
              <Wrench className="h-4 w-4 text-[#1677ff]" />
              业务工具管理（内置 {allTools.length - customTools.length} + 自定义 {customTools.length}）
            </div>
            <div className="text-[11px] text-slate-400">
              动态挂载 HTTP / 内部微服务接口为 Agent 工具，自动继承 JWT 鉴权、敏感脱敏、防注入与人工审批门禁
            </div>
          </div>
          <Button
            variant="primary"
            size="sm"
            icon={<Plus className="h-3.5 w-3.5" />}
            onClick={() => setModalOpen(true)}
          >
            新增自定义工具
          </Button>
        </div>

        <div className="table-wrapper">
          <table className="tian-table">
            <thead>
              <tr>
                <th>工具编码</th>
                <th>功能描述（供模型理解）</th>
                <th>来源</th>
                <th>风险等级</th>
                <th>审批门禁</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {allTools.map((t) => {
                const risk = RISK_ZH[t.risk_level] || { label: t.risk_level, tone: 'blue' as const };
                const isCustom = customNames.has(t.name);
                return (
                  <tr key={t.name}>
                    <td className="font-mono text-xs font-medium text-slate-900">{t.name}</td>
                    <td className="max-w-md text-xs text-slate-600">{t.description}</td>
                    <td>
                      <StatusTag tone={isCustom ? 'purple' : 'default'}>
                        {isCustom ? '自定义配置' : '系统内置'}
                      </StatusTag>
                    </td>
                    <td>
                      <StatusTag tone={risk.tone}>{risk.label}</StatusTag>
                    </td>
                    <td>
                      <StatusTag tone={t.requires_hitl ? 'orange' : 'green'}>
                        {t.requires_hitl ? '人工确认后执行' : '自动放行'}
                      </StatusTag>
                    </td>
                    <td>
                      {isCustom ? (
                        <Button
                          size="sm"
                          variant="danger"
                          icon={<Trash2 className="h-3 w-3" />}
                          loading={busy === `del-${t.name}`}
                          onClick={() => void handleDelete(t.name)}
                        >
                          删除
                        </Button>
                      ) : (
                        <span className="text-[11px] text-slate-400">内置只读保护</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      <ModalDialog open={modalOpen} onClose={() => setModalOpen(false)} title="新增自定义 HTTP 工具">
        <div className="space-y-3 text-xs">
          <div className="flex flex-wrap gap-1.5">
            <button
              type="button"
              className="rounded border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] hover:border-blue-300 hover:bg-blue-50"
              onClick={() => {
                setName('iot.get_summary');
                setDescription('获取当前平台 IoT 设备总数、在线数与告警统计摘要');
                setMethod('GET');
                setUrl('http://iot-service:8002/api/v1/iot/summary');
                setRiskLevel('LOW');
                setRequiresHitl(false);
              }}
            >
              示例：IoT 汇总统计
            </button>
            <button
              type="button"
              className="rounded border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] hover:border-blue-300 hover:bg-blue-50"
              onClick={() => {
                setName('iam.list_users');
                setDescription('查询当前租户可见的用户列表');
                setMethod('GET');
                setUrl('http://iam-service:8001/api/v1/users');
                setRiskLevel('LOW');
                setRequiresHitl(false);
              }}
            >
              示例：查询用户列表
            </button>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="tian-required mb-1 block font-medium text-slate-700">工具编码</span>
              <input
                className="ant-input w-full font-mono"
                placeholder="如 iot.get_summary"
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </label>
            <label className="block">
              <span className="mb-1 block font-medium text-slate-700">请求方法</span>
              <select
                className="ant-input w-full"
                value={method}
                onChange={(e) => setMethod(e.target.value as 'GET' | 'POST')}
              >
                <option value="GET">GET（查询）</option>
                <option value="POST">POST（提交/变更）</option>
              </select>
            </label>
          </div>

          <label className="block">
            <span className="tian-required mb-1 block font-medium text-slate-700">功能描述（决定模型何时调用）</span>
            <input
              className="ant-input w-full"
              placeholder="清晰说明工具用途与参数含义"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </label>

          <label className="block">
            <span className="tian-required mb-1 block font-medium text-slate-700">目标接口 URL</span>
            <input
              className="ant-input w-full font-mono"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
            />
          </label>

          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="mb-1 block font-medium text-slate-700">风险等级</span>
              <select className="ant-input w-full" value={riskLevel} onChange={(e) => setRiskLevel(e.target.value)}>
                <option value="LOW">低风险</option>
                <option value="MEDIUM">中风险</option>
                <option value="HIGH">高风险（自动需审批）</option>
              </select>
            </label>
            <label className="block">
              <span className="mb-1 block font-medium text-slate-700">所需权限码</span>
              <input
                className="ant-input w-full font-mono"
                value={permission}
                onChange={(e) => setPermission(e.target.value)}
              />
            </label>
          </div>

          <label className="inline-flex cursor-pointer items-center gap-2 text-slate-700">
            <input
              type="checkbox"
              checked={requiresHitl}
              onChange={(e) => setRequiresHitl(e.target.checked)}
            />
            强制挂起等待人工审批（HITL）
          </label>

          <label className="block">
            <span className="mb-1 block font-medium text-slate-700">参数 JSON Schema</span>
            <textarea
              rows={3}
              className="ant-input w-full font-mono text-[11px]"
              value={schemaText}
              onChange={(e) => setSchemaText(e.target.value)}
            />
          </label>

          <div className="flex justify-end gap-2 border-t border-slate-100 pt-3">
            <Button onClick={() => setModalOpen(false)}>取消</Button>
            <Button variant="primary" loading={busy === 'save'} onClick={() => void handleSave()}>
              注册工具
            </Button>
          </div>
        </div>
      </ModalDialog>
    </div>
  );
};
