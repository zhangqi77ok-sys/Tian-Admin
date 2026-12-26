import React, { useCallback, useEffect, useState } from 'react';
import { PlugZap, Plus, Power, RefreshCw, Sparkles, Trash2, Wrench } from 'lucide-react';
import { ModalDialog } from '../ModalDialog';
import { Button } from '../ui/Button';
import { StatusTag } from '../ui/StatusTag';
import { toast } from '../ui/Toast';
import { apiClient } from '../../lib/apiClient';

interface SkillItem {
  id: string;
  name: string;
  description: string;
  category: string;
  instructions: string;
  bound_tools: string[];
  enabled: boolean;
}

interface McpServerItem {
  id: string;
  name: string;
  transport: string;
  url: string;
  description: string;
  enabled: boolean;
  has_auth: boolean;
  discovered_tools: string[];
  last_status: string;
}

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
}

const RISK_ZH: Record<string, { label: string; tone: 'green' | 'blue' | 'orange' | 'red' }> = {
  LOW: { label: '低风险', tone: 'green' },
  MEDIUM: { label: '中风险', tone: 'blue' },
  HIGH: { label: '高风险（需审批）', tone: 'orange' },
  CRITICAL: { label: '极高危（强制审批）', tone: 'red' },
};

const MCP_STATUS_ZH: Record<string, { label: string; tone: 'green' | 'orange' | 'red' | 'default' }> = {
  HEALTHY: { label: '已连通', tone: 'green' },
  PENDING: { label: '待探测', tone: 'default' },
  UNREACHABLE: { label: '不可达', tone: 'red' },
};

export const AiToolsPanel: React.FC = () => {
  const [subTab, setSubTab] = useState<'skills' | 'mcp' | 'tools'>('skills');
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [mcpServers, setMcpServers] = useState<McpServerItem[]>([]);
  const [allTools, setAllTools] = useState<BuiltinTool[]>([]);
  const [customTools, setCustomTools] = useState<CustomTool[]>([]);
  const [busy, setBusy] = useState<string | null>(null);

  // Skill Modal
  const [skillModal, setSkillModal] = useState(false);
  const [skId, setSkId] = useState('');
  const [skName, setSkName] = useState('');
  const [skDesc, setSkDesc] = useState('');
  const [skCat] = useState('OPS');
  const [skInst, setSkInst] = useState('');
  const [skTools, setSkTools] = useState<string[]>([]);

  // MCP Modal
  const [mcpModal, setMcpModal] = useState(false);
  const [mcId, setMcId] = useState('');
  const [mcName, setMcName] = useState('');
  const [mcTransport, setMcTransport] = useState('streamable_http');
  const [mcUrl, setMcUrl] = useState('');
  const [mcAuth, setMcAuth] = useState('');
  const [mcDesc, setMcDesc] = useState('');

  // Custom Tool Modal
  const [toolModal, setToolModal] = useState(false);
  const [tName, setTName] = useState('');
  const [tDesc, setTDesc] = useState('');
  const [tMethod, setTMethod] = useState<'GET' | 'POST'>('GET');
  const [tUrl, setTUrl] = useState('http://iot-service:8002/api/v1/iot/summary');
  const [tRisk, setTRisk] = useState('LOW');
  const [tHitl, setTHitl] = useState(false);

  const loadAll = useCallback(async () => {
    const [skRes, mcRes, rRes, cRes] = await Promise.all([
      apiClient.request<SkillItem[]>('/ai-api/api/v1/ai/skills'),
      apiClient.request<McpServerItem[]>('/ai-api/api/v1/ai/mcp-servers'),
      apiClient.request<{ tools: BuiltinTool[] }>('/ai-api/api/v1/ai/harness/registry'),
      apiClient.request<CustomTool[]>('/ai-api/api/v1/ai/tools/custom'),
    ]);
    setSkills(skRes.data || []);
    setMcpServers(mcRes.data || []);
    setAllTools(rRes.data?.tools || []);
    setCustomTools(cRes.data || []);
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const customNames = new Set(customTools.map((t) => t.name));

  const saveSkill = async () => {
    if (!skId.trim() || !skName.trim() || !skInst.trim()) {
      toast.error('请填写技能编码、名称与执行指令');
      return;
    }
    setBusy('save-sk');
    try {
      await apiClient.request('/ai-api/api/v1/ai/skills', {
        method: 'POST',
        body: {
          id: skId.trim(),
          name: skName.trim(),
          description: skDesc.trim() || skName.trim(),
          category: skCat,
          instructions: skInst.trim(),
          bound_tools: skTools,
          enabled: true,
        },
      });
      setSkillModal(false);
      toast.success('Skill 技能包已保存');
      await loadAll();
    } finally {
      setBusy(null);
    }
  };

  const toggleSkill = async (id: string) => {
    setBusy(`tog-${id}`);
    try {
      await apiClient.request(`/ai-api/api/v1/ai/skills/${encodeURIComponent(id)}/toggle`, {
        method: 'POST',
      });
      await loadAll();
    } finally {
      setBusy(null);
    }
  };

  const deleteSkill = async (id: string) => {
    setBusy(`del-sk-${id}`);
    try {
      await apiClient.request(`/ai-api/api/v1/ai/skills/${encodeURIComponent(id)}`, { method: 'DELETE' });
      toast.success('已删除 Skill');
      await loadAll();
    } finally {
      setBusy(null);
    }
  };

  const saveMcp = async () => {
    if (!mcId.trim() || !mcName.trim() || !mcUrl.trim()) {
      toast.error('请填写 MCP 标识、名称与服务地址');
      return;
    }
    setBusy('save-mc');
    try {
      await apiClient.request('/ai-api/api/v1/ai/mcp-servers', {
        method: 'POST',
        body: {
          id: mcId.trim(),
          name: mcName.trim(),
          transport: mcTransport,
          url: mcUrl.trim(),
          auth_header_value: mcAuth.trim(),
          description: mcDesc.trim(),
          enabled: true,
        },
      });
      setMcpModal(false);
      setMcAuth('');
      toast.success('MCP Server 已登记，点击「同步工具」探测远端能力');
      await loadAll();
    } finally {
      setBusy(null);
    }
  };

  const discoverMcp = async (id: string) => {
    setBusy(`disc-${id}`);
    try {
      const res = await apiClient.request<{ ok: boolean; tool_count?: number; detail?: string }>(
        `/ai-api/api/v1/ai/mcp-servers/${encodeURIComponent(id)}/discover`,
        { method: 'POST' }
      );
      if (res.data.ok) {
        toast.success(`同步成功，发现 ${res.data.tool_count || 0} 个远端工具`);
      } else {
        toast.error(`探测失败：${res.data.detail || '请检查地址或鉴权凭证'}`);
      }
      await loadAll();
    } finally {
      setBusy(null);
    }
  };

  const saveCustomTool = async () => {
    if (!tName.trim() || !tDesc.trim() || !tUrl.trim()) {
      toast.error('请填写工具编码、描述与接口地址');
      return;
    }
    setBusy('save-tool');
    try {
      await apiClient.request('/ai-api/api/v1/ai/tools/custom', {
        method: 'POST',
        body: {
          name: tName.trim(),
          description: tDesc.trim(),
          method: tMethod,
          url: tUrl.trim(),
          risk_level: tRisk,
          requires_hitl: tHitl,
        },
      });
      setToolModal(false);
      toast.success('自定义工具已注册');
      await loadAll();
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="tian-segmented" role="tablist">
          <button
            type="button"
            role="tab"
            data-active={subTab === 'skills'}
            className="tian-seg-btn"
            onClick={() => setSubTab('skills')}
          >
            <Sparkles className="mr-1 inline h-3.5 w-3.5" />
            Skill 技能包 ({skills.length})
          </button>
          <button
            type="button"
            role="tab"
            data-active={subTab === 'mcp'}
            className="tian-seg-btn"
            onClick={() => setSubTab('mcp')}
          >
            <PlugZap className="mr-1 inline h-3.5 w-3.5" />
            MCP 服务 ({mcpServers.length})
          </button>
          <button
            type="button"
            role="tab"
            data-active={subTab === 'tools'}
            className="tian-seg-btn"
            onClick={() => setSubTab('tools')}
          >
            <Wrench className="mr-1 inline h-3.5 w-3.5" />
            原子工具 ({allTools.length})
          </button>
        </div>

        <div className="flex gap-2">
          {subTab === 'skills' && (
            <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setSkillModal(true)}>
              新建 Skill
            </Button>
          )}
          {subTab === 'mcp' && (
            <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setMcpModal(true)}>
              接入 MCP Server
            </Button>
          )}
          {subTab === 'tools' && (
            <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setToolModal(true)}>
              注册 HTTP 工具
            </Button>
          )}
          <Button size="sm" icon={<RefreshCw className="h-3.5 w-3.5" />} onClick={() => void loadAll()}>
            刷新
          </Button>
        </div>
      </div>

      {/* ---------- Skill 技能包 ---------- */}
      {subTab === 'skills' && (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          {skills.map((sk) => (
            <div key={sk.id} className="ant-card flex flex-col justify-between p-4 text-xs">
              <div>
                <div className="flex items-center justify-between gap-2">
                  <div>
                    <span className="text-[13px] font-semibold text-slate-900">{sk.name}</span>
                    <span className="ml-2 font-mono text-[11px] text-slate-400">{sk.id}</span>
                  </div>
                  <StatusTag tone={sk.enabled ? 'green' : 'default'} dot>
                    {sk.enabled ? '已启用' : '已停用'}
                  </StatusTag>
                </div>
                <p className="mt-1.5 text-slate-600">{sk.description}</p>
                <div className="mt-2 rounded bg-slate-50 p-2 text-[11px] leading-relaxed text-slate-500">
                  {sk.instructions}
                </div>
                <div className="mt-2 flex flex-wrap gap-1">
                  {sk.bound_tools.map((bt) => (
                    <StatusTag key={bt} tone="blue">
                      {bt}
                    </StatusTag>
                  ))}
                </div>
              </div>
              <div className="mt-3 flex justify-end gap-1.5 border-t border-slate-100 pt-2.5">
                <Button size="sm" icon={<Power className="h-3 w-3" />} loading={busy === `tog-${sk.id}`} onClick={() => void toggleSkill(sk.id)}>
                  {sk.enabled ? '停用' : '启用'}
                </Button>
                <Button size="sm" variant="danger" icon={<Trash2 className="h-3 w-3" />} loading={busy === `del-sk-${sk.id}`} onClick={() => void deleteSkill(sk.id)}>
                  删除
                </Button>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* ---------- MCP 服务 ---------- */}
      {subTab === 'mcp' && (
        <div className="ant-card overflow-hidden">
          <div className="table-wrapper">
            <table className="tian-table">
              <thead>
                <tr>
                  <th>MCP 服务名称</th>
                  <th>传输协议</th>
                  <th>服务地址</th>
                  <th>鉴权</th>
                  <th>已同步工具</th>
                  <th>状态</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {mcpServers.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="py-12 text-center text-xs text-slate-400">
                      尚未接入外部 MCP Server，点击右上角「接入 MCP Server」添加支持 Streamable HTTP / SSE 的标准协议服务
                    </td>
                  </tr>
                ) : (
                  mcpServers.map((m) => {
                    const st = MCP_STATUS_ZH[m.last_status] || { label: m.last_status, tone: 'orange' as const };
                    return (
                      <tr key={m.id}>
                        <td>
                          <div className="font-medium text-slate-900">{m.name}</div>
                          <div className="font-mono text-[11px] text-slate-400">{m.id}</div>
                        </td>
                        <td className="font-mono text-xs">{m.transport}</td>
                        <td className="font-mono text-xs text-slate-500">{m.url}</td>
                        <td>
                          <StatusTag tone={m.has_auth ? 'green' : 'default'}>
                            {m.has_auth ? '已加密凭证' : '无'}
                          </StatusTag>
                        </td>
                        <td className="text-xs text-slate-600">
                          {m.discovered_tools.length > 0 ? `${m.discovered_tools.length} 个` : '-'}
                        </td>
                        <td>
                          <StatusTag tone={st.tone} dot>
                            {st.label}
                          </StatusTag>
                        </td>
                        <td>
                          <div className="flex gap-1.5">
                            <Button size="sm" loading={busy === `disc-${m.id}`} onClick={() => void discoverMcp(m.id)}>
                              同步工具
                            </Button>
                            <Button
                              size="sm"
                              variant="danger"
                              icon={<Trash2 className="h-3 w-3" />}
                              onClick={() =>
                                void apiClient
                                  .request(`/ai-api/api/v1/ai/mcp-servers/${encodeURIComponent(m.id)}`, { method: 'DELETE' })
                                  .then(() => loadAll())
                              }
                            >
                              删除
                            </Button>
                          </div>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* ---------- 原子工具 ---------- */}
      {subTab === 'tools' && (
        <div className="ant-card overflow-hidden">
          <div className="table-wrapper">
            <table className="tian-table">
              <thead>
                <tr>
                  <th>工具编码</th>
                  <th>功能描述</th>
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
                        <StatusTag tone={isCustom ? 'purple' : 'default'}>{isCustom ? '自定义' : '系统内置'}</StatusTag>
                      </td>
                      <td>
                        <StatusTag tone={risk.tone}>{risk.label}</StatusTag>
                      </td>
                      <td>
                        <StatusTag tone={t.requires_hitl ? 'orange' : 'green'}>
                          {t.requires_hitl ? '人工审批' : '自动放行'}
                        </StatusTag>
                      </td>
                      <td>
                        {isCustom ? (
                          <Button
                            size="sm"
                            variant="danger"
                            icon={<Trash2 className="h-3 w-3" />}
                            onClick={() =>
                              void apiClient
                                .request(`/ai-api/api/v1/ai/tools/custom/${encodeURIComponent(t.name)}`, { method: 'DELETE' })
                                .then(() => loadAll())
                            }
                          >
                            删除
                          </Button>
                        ) : (
                          <span className="text-[11px] text-slate-400">内置只读</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Skill 弹窗 */}
      <ModalDialog open={skillModal} onClose={() => setSkillModal(false)} title="新建业务 Skill 技能包">
        <div className="space-y-3 text-xs">
          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="tian-required mb-1 block font-medium">技能编码</span>
              <input className="ant-input w-full font-mono" placeholder="如 ehs-hazard-review" value={skId} onChange={(e) => setSkId(e.target.value)} />
            </label>
            <label className="block">
              <span className="tian-required mb-1 block font-medium">技能名称</span>
              <input className="ant-input w-full" placeholder="如 隐患复核专家" value={skName} onChange={(e) => setSkName(e.target.value)} />
            </label>
          </div>
          <label className="block">
            <span className="mb-1 block font-medium">简介描述</span>
            <input className="ant-input w-full" value={skDesc} onChange={(e) => setSkDesc(e.target.value)} />
          </label>
          <label className="block">
            <span className="tian-required mb-1 block font-medium">技能 SOP 指令（SKILL Prompt）</span>
            <textarea rows={4} className="ant-input w-full" placeholder="描述 AI 执行本技能时必须遵守的步骤、输出格式与安全约束" value={skInst} onChange={(e) => setSkInst(e.target.value)} />
          </label>
          <div>
            <span className="mb-1 block font-medium">绑定工具白名单：</span>
            <div className="flex flex-wrap gap-1.5">
              {allTools.map((t) => {
                const active = skTools.includes(t.name);
                return (
                  <button
                    key={t.name}
                    type="button"
                    onClick={() => setSkTools((prev) => (active ? prev.filter((x) => x !== t.name) : [...prev, t.name]))}
                    className={`rounded border px-2 py-1 font-mono text-[11px] ${active ? 'border-[#1677ff] bg-blue-50 text-[#1677ff]' : 'border-slate-200 text-slate-500'}`}
                  >
                    {t.name}
                  </button>
                );
              })}
            </div>
          </div>
          <div className="flex justify-end gap-2 border-t border-slate-100 pt-3">
            <Button onClick={() => setSkillModal(false)}>取消</Button>
            <Button variant="primary" loading={busy === 'save-sk'} onClick={() => void saveSkill()}>
              保存 Skill
            </Button>
          </div>
        </div>
      </ModalDialog>

      {/* MCP 弹窗 */}
      <ModalDialog open={mcpModal} onClose={() => setMcpModal(false)} title="接入标准 MCP Server">
        <div className="space-y-3 text-xs">
          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="tian-required mb-1 block font-medium">服务 ID</span>
              <input className="ant-input w-full font-mono" placeholder="如 erp-mcp" value={mcId} onChange={(e) => setMcId(e.target.value)} />
            </label>
            <label className="block">
              <span className="tian-required mb-1 block font-medium">显示名称</span>
              <input className="ant-input w-full" placeholder="如 ERP 物资查询 MCP" value={mcName} onChange={(e) => setMcName(e.target.value)} />
            </label>
          </div>
          <div className="grid grid-cols-3 gap-3">
            <label className="block">
              <span className="mb-1 block font-medium">传输协议</span>
              <select className="ant-input w-full" value={mcTransport} onChange={(e) => setMcTransport(e.target.value)}>
                <option value="streamable_http">Streamable HTTP</option>
                <option value="sse">SSE</option>
              </select>
            </label>
            <label className="col-span-2 block">
              <span className="tian-required mb-1 block font-medium">MCP 端点 URL</span>
              <input className="ant-input w-full font-mono" placeholder="https://example.com/mcp" value={mcUrl} onChange={(e) => setMcUrl(e.target.value)} />
            </label>
          </div>
          <label className="block">
            <span className="mb-1 block font-medium">鉴权 Token / Authorization（AES 加密存储，可留空）</span>
            <input type="password" className="ant-input w-full font-mono" value={mcAuth} onChange={(e) => setMcAuth(e.target.value)} />
          </label>
          <label className="block">
            <span className="mb-1 block font-medium">说明</span>
            <input className="ant-input w-full" value={mcDesc} onChange={(e) => setMcDesc(e.target.value)} />
          </label>
          <div className="flex justify-end gap-2 border-t border-slate-100 pt-3">
            <Button onClick={() => setMcpModal(false)}>取消</Button>
            <Button variant="primary" loading={busy === 'save-mc'} onClick={() => void saveMcp()}>
              保存并登记
            </Button>
          </div>
        </div>
      </ModalDialog>

      {/* 自定义 HTTP 工具弹窗 */}
      <ModalDialog open={toolModal} onClose={() => setToolModal(false)} title="注册自定义 HTTP 工具">
        <div className="space-y-3 text-xs">
          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="tian-required mb-1 block font-medium">工具编码</span>
              <input className="ant-input w-full font-mono" placeholder="如 iot.get_summary" value={tName} onChange={(e) => setTName(e.target.value)} />
            </label>
            <label className="block">
              <span className="mb-1 block font-medium">方法</span>
              <select className="ant-input w-full" value={tMethod} onChange={(e) => setTMethod(e.target.value as 'GET' | 'POST')}>
                <option value="GET">GET</option>
                <option value="POST">POST</option>
              </select>
            </label>
          </div>
          <label className="block">
            <span className="tian-required mb-1 block font-medium">描述</span>
            <input className="ant-input w-full" value={tDesc} onChange={(e) => setTDesc(e.target.value)} />
          </label>
          <label className="block">
            <span className="tian-required mb-1 block font-medium">目标 URL</span>
            <input className="ant-input w-full font-mono" value={tUrl} onChange={(e) => setTUrl(e.target.value)} />
          </label>
          <div className="grid grid-cols-2 gap-3">
            <select className="ant-input w-full" value={tRisk} onChange={(e) => setTRisk(e.target.value)}>
              <option value="LOW">低风险</option>
              <option value="MEDIUM">中风险</option>
              <option value="HIGH">高风险（需审批）</option>
            </select>
            <label className="inline-flex cursor-pointer items-center gap-2">
              <input type="checkbox" checked={tHitl} onChange={(e) => setTHitl(e.target.checked)} />
              强制人工审批
            </label>
          </div>
          <div className="flex justify-end gap-2 border-t border-slate-100 pt-3">
            <Button onClick={() => setToolModal(false)}>取消</Button>
            <Button variant="primary" loading={busy === 'save-tool'} onClick={() => void saveCustomTool()}>
              注册
            </Button>
          </div>
        </div>
      </ModalDialog>
    </div>
  );
};
