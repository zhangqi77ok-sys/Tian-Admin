import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Background,
  BackgroundVariant,
  Controls,
  Handle,
  MarkerType,
  MiniMap,
  Position,
  ReactFlow,
  addEdge,
  useEdgesState,
  useNodesState,
  type Connection,
  type Edge,
  type Node,
  type NodeProps,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import {
  CheckCircle2,
  GitBranch,
  Play,
  Plus,
  RefreshCw,
  Save,
  Search,
  Send,
  Trash2,
  UserCheck,
  X,
} from 'lucide-react';
import { ModalDialog } from '../components/ModalDialog';
import { Button } from '../components/ui/Button';
import { StatusTag } from '../components/ui/StatusTag';
import { useApp } from '../context/AppContext';
import { apiClient } from '../lib/apiClient';
import type { DepartmentOut, PositionOut, RoleOut, TenantOut, UserOut } from '../types/api';

interface WfDefinition {
  id: string;
  tenant_id: string;
  wf_key: string;
  version: number;
  name: string;
  description: string | null;
  form_key: string | null;
  graph_dsl: { nodes: Node[]; edges: Edge[] };
  is_published: boolean;
}

const StartNode: React.FC<NodeProps> = ({ data, selected }) => (
  <div
    className={`w-[170px] overflow-hidden rounded-xl border bg-white shadow-md transition ${
      selected ? 'border-[#1677ff] ring-4 ring-[#1677ff]/15' : 'border-[#dbeafe]'
    }`}
  >
    <div className="flex items-center gap-1.5 bg-gradient-to-r from-[#1677ff] to-[#3b82f6] px-3 py-1.5 text-xs font-medium text-white">
      <Play className="h-3.5 w-3.5 fill-white" />
      发起节点
    </div>
    <div className="px-3 py-2.5 text-xs font-medium text-black/80">
      {String(data?.label ?? '发起申请')}
    </div>
    <Handle type="source" position={Position.Right} className="!h-2.5 !w-2.5 !bg-[#1677ff]" />
  </div>
);

const ApprovalNode: React.FC<NodeProps> = ({ data, selected }) => {
  const mode = String(data?.approvalMode ?? 'OR_SIGN');
  const assigneeName = String(data?.assigneeLabel ?? '');
  return (
    <div
      className={`w-[196px] overflow-hidden rounded-xl border bg-white shadow-md transition ${
        selected ? 'border-[#fa8c16] ring-4 ring-[#fa8c16]/15' : 'border-[#fde68a]'
      }`}
    >
      <Handle type="target" position={Position.Left} className="!h-2.5 !w-2.5 !bg-[#fa8c16]" />
      <div className="flex items-center justify-between bg-gradient-to-r from-[#fa8c16] to-[#f59e0b] px-3 py-1.5 text-xs font-medium text-white">
        <span className="inline-flex items-center gap-1">
          <UserCheck className="h-3.5 w-3.5" />
          审批人
        </span>
        <span className="rounded bg-white/25 px-1.5 py-0.5 text-[10px]">
          {mode === 'AND_SIGN' ? '会签' : '或签'}
        </span>
      </div>
      <div className="space-y-1 px-3 py-2.5">
        <div className="text-xs font-semibold text-black/85">{String(data?.label ?? '审批节点')}</div>
        <div className="truncate text-[11px] text-black/45">
          {assigneeName || '默认按租户解析'}
        </div>
      </div>
      <Handle type="source" position={Position.Right} className="!h-2.5 !w-2.5 !bg-[#fa8c16]" />
    </div>
  );
};

const ConditionNode: React.FC<NodeProps> = ({ data, selected }) => (
  <div
    className={`w-[176px] overflow-hidden rounded-xl border bg-white shadow-md transition ${
      selected ? 'border-[#722ed1] ring-4 ring-[#722ed1]/15' : 'border-[#e9d5ff]'
    }`}
  >
    <Handle type="target" position={Position.Left} className="!h-2.5 !w-2.5 !bg-[#722ed1]" />
    <div className="flex items-center gap-1.5 bg-gradient-to-r from-[#722ed1] to-[#9333ea] px-3 py-1.5 text-xs font-medium text-white">
      <GitBranch className="h-3.5 w-3.5" />
      条件分支
    </div>
    <div className="px-3 py-2.5">
      <div className="text-xs font-semibold text-black/85">{String(data?.label ?? '条件判断')}</div>
      <div className="mt-0.5 text-[11px] text-black/45">按连线条件自动分流</div>
    </div>
    <Handle type="source" position={Position.Right} className="!h-2.5 !w-2.5 !bg-[#722ed1]" />
  </div>
);

const EndNode: React.FC<NodeProps> = ({ data, selected }) => (
  <div
    className={`w-[150px] overflow-hidden rounded-xl border bg-white shadow-md transition ${
      selected ? 'border-[#52c41a] ring-4 ring-[#52c41a]/15' : 'border-[#bbf7d0]'
    }`}
  >
    <Handle type="target" position={Position.Left} className="!h-2.5 !w-2.5 !bg-[#52c41a]" />
    <div className="flex items-center gap-1.5 bg-gradient-to-r from-[#16a34a] to-[#22c55e] px-3 py-1.5 text-xs font-medium text-white">
      <CheckCircle2 className="h-3.5 w-3.5" />
      流程结束
    </div>
    <div className="px-3 py-2.5 text-xs font-medium text-black/80">
      {String(data?.label ?? '归档完成')}
    </div>
  </div>
);

const NODE_TYPES = {
  start: StartNode,
  input: StartNode,
  approval: ApprovalNode,
  default: ApprovalNode,
  condition: ConditionNode,
  end: EndNode,
  output: EndNode,
};

function decorateEdges(edges: Edge[]): Edge[] {
  return (Array.isArray(edges) ? edges : [])
    .filter((e) => e && typeof e.source === 'string' && typeof e.target === 'string')
    .map((e, idx) => ({
      ...e,
      id: String(e.id || `edge_${idx}_${e.source}_${e.target}`),
      type: 'smoothstep',
      markerEnd: { type: MarkerType.ArrowClosed, color: '#64748b' },
      style: { stroke: e.label ? '#722ed1' : '#64748b', strokeWidth: 2 },
      labelStyle: { fontSize: 11, fontWeight: 600, fill: '#531dab' },
      labelBgStyle: { fill: '#f9f0ff', fillOpacity: 0.96, stroke: '#d3adf7', strokeWidth: 1 },
      labelBgPadding: [6, 3] as [number, number],
      labelBgBorderRadius: 6,
    }));
}

export const WorkflowManagePage: React.FC = () => {
  const { session } = useApp();
  const [defs, setDefs] = useState<WfDefinition[]>([]);
  const [users, setUsers] = useState<UserOut[]>([]);
  const [roles, setRoles] = useState<RoleOut[]>([]);
  const [positions, setPositions] = useState<PositionOut[]>([]);
  const [departments, setDepartments] = useState<DepartmentOut[]>([]);
  const [tenants, setTenants] = useState<TenantOut[]>([]);
  const [selectedDef, setSelectedDef] = useState<WfDefinition | null>(null);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [selectedEdgeId, setSelectedEdgeId] = useState<string | null>(null);
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [wfKeyword, setWfKeyword] = useState('');
  const [wfStatusFilter, setWfStatusFilter] = useState<'all' | 'published' | 'draft'>('all');

  const [createOpen, setCreateOpen] = useState(false);
  const [newKey, setNewKey] = useState('');
  const [newName, setNewName] = useState('');
  const [startOpen, setStartOpen] = useState(false);
  const [startTitle, setStartTitle] = useState('');
  const [startVars, setStartVars] = useState('{"amount": 8000}');

  const userMap = useMemo(() => new Map(users.map((u) => [u.id, u.display_name])), [users]);

  const filteredDefs = useMemo(() => {
    const kw = wfKeyword.trim().toLowerCase();
    return defs.filter((d) => {
      if (kw && !`${d.name} ${d.wf_key} ${d.form_key ?? ''}`.toLowerCase().includes(kw)) return false;
      if (wfStatusFilter === 'published' && !d.is_published) return false;
      if (wfStatusFilter === 'draft' && d.is_published) return false;
      return true;
    });
  }, [defs, wfKeyword, wfStatusFilter]);

  const hydrateNodes = useCallback(
    (rawNodes: Node[], map: Map<string, string>) =>
      (Array.isArray(rawNodes) ? rawNodes : []).map((n, idx) => {
        const safeData =
          n?.data && typeof n.data === 'object' ? (n.data as Record<string, unknown>) : {};
        const ids = Array.isArray(safeData.assigneeIds) ? (safeData.assigneeIds as string[]) : [];
        const assigneeLabel = ids.length > 0 ? map.get(ids[0]) || ids[0] : '';
        const rawPos = n?.position as { x?: unknown; y?: unknown } | undefined;
        const hasValidPos =
          rawPos &&
          typeof rawPos.x === 'number' &&
          Number.isFinite(rawPos.x) &&
          typeof rawPos.y === 'number' &&
          Number.isFinite(rawPos.y);
        const position = hasValidPos
          ? { x: rawPos.x as number, y: rawPos.y as number }
          : { x: 60 + idx * 240, y: 140 };
        return {
          ...n,
          id: String(n?.id || `node_${idx}`),
          position,
          type: String(safeData.nodeType || n?.type || 'approval'),
          data: { ...safeData, assigneeLabel },
        };
      }),
    []
  );

  const loadAll = useCallback(async () => {
    const [dRes, uRes, tRes, rRes, pRes] = await Promise.all([
      apiClient.get<WfDefinition[]>('/iam-api/api/v1/workflows/definitions'),
      apiClient.get<UserOut[]>('/iam-api/api/v1/users'),
      apiClient.get<TenantOut[]>('/iam-api/api/v1/tenants'),
      apiClient.get<RoleOut[]>('/iam-api/api/v1/roles'),
      apiClient.get<PositionOut[]>('/iam-api/api/v1/positions'),
    ]);
    const uMap = new Map(uRes.data.map((u) => [u.id, u.display_name]));
    setDefs(dRes.data);
    setUsers(uRes.data);
    setTenants(tRes.data);
    setRoles(rRes.data);
    setPositions(pRes.data);
    const activeTid = selectedDef?.tenant_id || dRes.data[0]?.tenant_id || tRes.data[0]?.id;
    if (activeTid) {
      const deptRes = await apiClient.get<DepartmentOut[]>(
        `/iam-api/api/v1/departments?tenant_id=${encodeURIComponent(activeTid)}`
      );
      setDepartments(deptRes.data);
    }
    if (!selectedDef && dRes.data.length > 0) {
      const first = dRes.data[0];
      setSelectedDef(first);
      setNodes(hydrateNodes((first.graph_dsl?.nodes ?? []) as Node[], uMap));
      setEdges(decorateEdges((first.graph_dsl?.edges ?? []) as Edge[]));
    }
  }, [hydrateNodes, selectedDef, setEdges, setNodes]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const selectDefinition = (d: WfDefinition) => {
    setSelectedDef(d);
    setSelectedNodeId(null);
    setSelectedEdgeId(null);
    setNodes(hydrateNodes((d.graph_dsl?.nodes ?? []) as Node[], userMap));
    setEdges(decorateEdges((d.graph_dsl?.edges ?? []) as Edge[]));
  };

  const onConnect = useCallback(
    (conn: Connection) =>
      setEdges((eds) =>
        decorateEdges(addEdge({ ...conn, animated: true }, eds))
      ),
    [setEdges]
  );

  const addNode = (nodeType: 'approval' | 'condition' | 'end') => {
    const id = `${nodeType}_${Date.now().toString(36)}`;
    const label = nodeType === 'approval' ? '新增审批节点' : nodeType === 'condition' ? '条件分支' : '归档完成';
    setNodes((nds) => [
      ...nds,
      {
        id,
        type: nodeType,
        position: { x: 260 + (nds.length % 4) * 50, y: 200 + (nds.length % 2) * 80 },
        data: { label, nodeType, approvalMode: 'OR_SIGN', assigneeType: 'USER', assigneeIds: [] },
      },
    ]);
    setSelectedNodeId(id);
    setSelectedEdgeId(null);
  };

  const deleteSelectedNode = () => {
    if (!selectedNodeId) return;
    setNodes((nds) => nds.filter((n) => n.id !== selectedNodeId));
    setEdges((eds) => eds.filter((e) => e.source !== selectedNodeId && e.target !== selectedNodeId));
    setSelectedNodeId(null);
  };

  const handleSaveGraph = async () => {
    if (!selectedDef) return;
    await apiClient.put(`/iam-api/api/v1/workflows/definitions/${selectedDef.id}`, {
      graph_dsl: { nodes, edges },
    });
    setFeedback(`已保存流程「${selectedDef.name}」v${selectedDef.version} 画布配置。`);
    void loadAll();
  };

  const handlePublish = async () => {
    if (!selectedDef) return;
    await apiClient.post(`/iam-api/api/v1/workflows/definitions/${selectedDef.id}/publish`, {});
    setFeedback(`流程「${selectedDef.name}」v${selectedDef.version} 已发布生效（新发起单据按此版本流转）。`);
    void loadAll();
  };

  const handleCreateDef = async (e: React.FormEvent) => {
    e.preventDefault();
    const targetTenant = tenants.find((t) => t.code === 'group-a') || tenants[0];
    if (!targetTenant) return;
    const res = await apiClient.post<WfDefinition>('/iam-api/api/v1/workflows/definitions', {
      tenant_id: targetTenant.id,
      wf_key: newKey.trim(),
      name: newName.trim(),
      graph_dsl: {
        nodes: [
          { id: 'start_1', type: 'start', position: { x: 80, y: 160 }, data: { label: '发起申请', nodeType: 'start' } },
          { id: 'approve_1', type: 'approval', position: { x: 320, y: 150 }, data: { label: '一级审批', nodeType: 'approval', approvalMode: 'OR_SIGN', assigneeType: 'USER', assigneeIds: [] } },
          { id: 'end_1', type: 'end', position: { x: 580, y: 160 }, data: { label: '归档完成', nodeType: 'end' } },
        ],
        edges: [
          { id: 'e1', source: 'start_1', target: 'approve_1', animated: true },
          { id: 'e2', source: 'approve_1', target: 'end_1', animated: true },
        ],
      },
    });
    setCreateOpen(false);
    setNewKey('');
    setNewName('');
    selectDefinition(res.data);
    void loadAll();
  };

  const handleStartInstance = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedDef || !session) return;
    let parsedVars: Record<string, unknown> = {};
    try {
      parsedVars = JSON.parse(startVars);
    } catch {
      setFeedback('流程变量必须是合法 JSON');
      return;
    }
    await apiClient.post('/iam-api/api/v1/workflows/instances/start', {
      tenant_id: selectedDef.tenant_id,
      wf_key: selectedDef.wf_key,
      biz_type: 'MANUAL',
      biz_id: `manual-${Date.now()}`,
      title: startTitle.trim() || `${selectedDef.name} 实例`,
      initiator_id: session.user_id,
      variables: parsedVars,
    });
    setStartOpen(false);
    setStartTitle('');
    setFeedback('流程实例已发起，并冻结当前版本 DAG 快照。请前往「我的审批任务」处理！');
  };

  const activeNode = nodes.find((n) => n.id === selectedNodeId);
  const activeEdge = edges.find((e) => e.id === selectedEdgeId);

  const updateNodeData = (patch: Record<string, unknown>) => {
    if (!selectedNodeId) return;
    setNodes((nds) =>
      nds.map((n) => (n.id === selectedNodeId ? { ...n, data: { ...n.data, ...patch } } : n))
    );
  };

  const updateEdgeCondition = (cond: string) => {
    if (!selectedEdgeId) return;
    setEdges((eds) =>
      decorateEdges(
        eds.map((e) =>
          e.id === selectedEdgeId
            ? { ...e, label: cond || undefined, data: { ...e.data, condition: cond } }
            : e
        )
      )
    );
  };

  return (
    <div className="space-y-3">
      {/* Studio Top Bar */}
      <div className="ant-card flex flex-wrap items-center justify-between gap-2 px-4 py-2.5">
        <div className="flex flex-wrap items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#f9f0ff] text-[#722ed1]">
            <GitBranch className="h-4 w-4" />
          </div>
          <div>
            <div className="text-sm font-semibold text-black/88">
              {selectedDef ? selectedDef.name : '流程引擎设计器'}
              {selectedDef && (
                <StatusTag tone={selectedDef.is_published ? 'green' : 'orange'} className="ml-2">
                  v{selectedDef.version} {selectedDef.is_published ? '已发布' : '草稿'}
                </StatusTag>
              )}
            </div>
            <div className="text-[11px] text-black/45">
              拖拽节点编排审批流，点击连线可配置条件表达式（如 amount &gt;= 5000）
            </div>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="default" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateOpen(true)}>
            新增流程
          </Button>
          <Button variant="default" size="sm" icon={<RefreshCw className="h-3.5 w-3.5" />} onClick={() => void loadAll()} />
          {selectedDef && (
            <>
              <Button variant="default" size="sm" icon={<Save className="h-3.5 w-3.5" />} onClick={() => void handleSaveGraph()}>
                保存画布
              </Button>
              <Button variant="primary" size="sm" icon={<Play className="h-3.5 w-3.5" />} onClick={() => void handlePublish()}>
                发布版本
              </Button>
              <Button
                variant="success"
                size="sm"
                icon={<Send className="h-3.5 w-3.5" />}
                onClick={() => {
                  setStartTitle(`${selectedDef.name} - 审批测试`);
                  setStartOpen(true);
                }}
              >
                发起测试
              </Button>
            </>
          )}
        </div>
      </div>

      {feedback && (
        <div className="flex items-center justify-between rounded-md border border-blue-200 bg-blue-50 px-3.5 py-2 text-xs text-blue-700">
          <span>{feedback}</span>
          <button type="button" onClick={() => setFeedback(null)} className="text-blue-500 hover:underline">关闭</button>
        </div>
      )}

      {/* 3-Pane Studio */}
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-12">
        {/* Left List */}
        <div className="ant-card flex flex-col gap-2 p-3 lg:col-span-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-black/70">
              流程模板 ({filteredDefs.length}/{defs.length})
            </span>
            {(wfKeyword || wfStatusFilter !== 'all') && (
              <button
                type="button"
                className="inline-flex items-center gap-0.5 text-[11px] text-[var(--brand-primary)] hover:underline"
                onClick={() => {
                  setWfKeyword('');
                  setWfStatusFilter('all');
                }}
              >
                <X className="h-3 w-3" />
                清空
              </button>
            )}
          </div>
          <div className="relative">
            <Search className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-black/35" />
            <input
              className="ant-input h-8 w-full pl-7 pr-2 text-xs"
              value={wfKeyword}
              onChange={(e) => setWfKeyword(e.target.value)}
              placeholder="搜索名称 / 编码 / 表单"
            />
          </div>
          <select
            className="ant-input h-7.5 w-full px-2 text-[11px]"
            value={wfStatusFilter}
            onChange={(e) => setWfStatusFilter(e.target.value as 'all' | 'published' | 'draft')}
          >
            <option value="all">全部状态</option>
            <option value="published">已发布</option>
            <option value="draft">草稿</option>
          </select>
          <div className="flex flex-col gap-2 overflow-y-auto">
            {filteredDefs.map((d) => (
              <button
                key={d.id}
                type="button"
                onClick={() => selectDefinition(d)}
                className={`rounded-lg border px-2.5 py-2 text-left transition ${
                  selectedDef?.id === d.id
                    ? 'border-[var(--tian-primary)] bg-[var(--tian-primary-soft)] shadow-sm'
                    : 'border-[#eef0f4] hover:border-black/20 hover:bg-[#fafbfc]'
                }`}
              >
                <div className="truncate text-xs font-medium text-black/88">{d.name}</div>
                <div className="mt-1 flex items-center justify-between">
                  <span className="truncate font-mono text-[10px] text-black/40">{d.wf_key}</span>
                  <span className={`h-1.5 w-1.5 rounded-full ${d.is_published ? 'bg-emerald-500' : 'bg-amber-400'}`} />
                </div>
              </button>
            ))}
            {filteredDefs.length === 0 && (
              <div className="rounded-lg border border-dashed border-[#e5e7eb] px-2 py-6 text-center text-[11px] text-black/40">
                无匹配流程模板
              </div>
            )}
          </div>
        </div>

        {/* Center Canvas */}
        <div className="ant-card relative h-[560px] overflow-hidden lg:col-span-7">
          <div className="absolute left-1/2 top-3 z-10 flex -translate-x-1/2 items-center gap-1.5 rounded-full border border-[#e5e7eb] bg-white/95 px-2.5 py-1.5 shadow-md backdrop-blur">
            <Button variant="warning" size="xs" className="rounded-full" onClick={() => addNode('approval')}>
              + 审批节点
            </Button>
            <Button variant="default" size="xs" className="rounded-full border-[#d3adf7] bg-[#f9f0ff] text-[#722ed1]" onClick={() => addNode('condition')}>
              + 条件分支
            </Button>
            <Button variant="success" size="xs" className="rounded-full" onClick={() => addNode('end')}>
              + 结束节点
            </Button>
          </div>
          <ReactFlow
            nodes={nodes}
            edges={edges}
            nodeTypes={NODE_TYPES}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onConnect={onConnect}
            onNodeClick={(_e, node) => {
              setSelectedNodeId(node.id);
              setSelectedEdgeId(null);
            }}
            onEdgeClick={(_e, edge) => {
              setSelectedEdgeId(edge.id);
              setSelectedNodeId(null);
            }}
            onPaneClick={() => {
              setSelectedNodeId(null);
              setSelectedEdgeId(null);
            }}
            fitView
          >
            <Background variant={BackgroundVariant.Dots} gap={18} size={1.2} color="#cbd5e1" />
            <Controls />
            <MiniMap zoomable pannable className="!rounded-lg !border !border-[#e5e7eb]" />
          </ReactFlow>
        </div>

        {/* Right Property Drawer */}
        <div className="ant-card p-3.5 lg:col-span-3">
          <div className="mb-3 border-b border-[#f0f0f0] pb-2 text-xs font-semibold text-black/75">
            {activeNode ? '节点属性' : activeEdge ? '分支连线条件' : '属性面板'}
          </div>
          {activeNode ? (
            <div className="space-y-3">
              <div>
                <label className="tian-required mb-1 block text-xs text-black/65">节点名称</label>
                <input
                  className="ant-input w-full text-xs"
                  value={String(activeNode.data?.label ?? '')}
                  onChange={(e) => updateNodeData({ label: e.target.value })}
                />
              </div>
              {activeNode.type === 'approval' && (
                <>
                  <div>
                    <label className="mb-1 block text-xs text-black/65">审批方式</label>
                    <select
                      className="ant-input w-full text-xs"
                      value={String(activeNode.data?.approvalMode ?? 'OR_SIGN')}
                      onChange={(e) => updateNodeData({ approvalMode: e.target.value })}
                    >
                      <option value="OR_SIGN">或签（一人通过即可）</option>
                      <option value="AND_SIGN">会签（全部通过）</option>
                    </select>
                  </div>
                  <div>
                    <label className="mb-1 block text-xs text-black/65">审批对象类型</label>
                    <select
                      className="ant-input w-full text-xs"
                      value={String(activeNode.data?.assigneeType ?? 'USER')}
                      onChange={(e) =>
                        updateNodeData({
                          assigneeType: e.target.value,
                          assigneeIds: [],
                          roleCode: '',
                          positionCode: '',
                          deptId: '',
                          assigneeFieldKey: '',
                          assigneeLabel:
                            e.target.value === 'MANAGER'
                              ? '发起人直属上级'
                              : e.target.value === 'INITIATOR'
                                ? '流程发起人'
                                : '',
                        })
                      }
                    >
                      <option value="USER">指定人员</option>
                      <option value="ROLE">指定角色</option>
                      <option value="POSITION">指定岗位</option>
                      <option value="DEPARTMENT">指定部门</option>
                      <option value="MANAGER">直属上级</option>
                      <option value="FORM_FIELD">自定义表单字段</option>
                      <option value="INITIATOR">发起人本人</option>
                    </select>
                  </div>
                  {String(activeNode.data?.assigneeType ?? 'USER') === 'USER' && (
                    <div>
                      <label className="mb-1 block text-xs text-black/65">选择审批人</label>
                      <select
                        className="ant-input w-full text-xs"
                        value={((activeNode.data?.assigneeIds as string[]) ?? [])[0] ?? ''}
                        onChange={(e) =>
                          updateNodeData({
                            assigneeIds: e.target.value ? [e.target.value] : [],
                            assigneeLabel: e.target.value ? userMap.get(e.target.value) || '' : '',
                          })
                        }
                      >
                        <option value="">默认按租户解析</option>
                        {users.map((u) => (
                          <option key={u.id} value={u.id}>
                            {u.display_name} ({u.username})
                          </option>
                        ))}
                      </select>
                    </div>
                  )}
                  {String(activeNode.data?.assigneeType) === 'ROLE' && (
                    <div>
                      <label className="mb-1 block text-xs text-black/65">选择角色</label>
                      <select
                        className="ant-input w-full text-xs"
                        value={String(activeNode.data?.roleCode ?? '')}
                        onChange={(e) => {
                          const r = roles.find((x) => x.code === e.target.value);
                          updateNodeData({ roleCode: e.target.value, assigneeLabel: r ? `角色: ${r.name}` : '' });
                        }}
                      >
                        <option value="">请选择角色</option>
                        {roles.map((r) => <option key={r.id} value={r.code}>{r.name}</option>)}
                      </select>
                    </div>
                  )}
                  {String(activeNode.data?.assigneeType) === 'POSITION' && (
                    <div>
                      <label className="mb-1 block text-xs text-black/65">选择岗位</label>
                      <select
                        className="ant-input w-full text-xs"
                        value={String(activeNode.data?.positionCode ?? '')}
                        onChange={(e) => {
                          const p = positions.find((x) => x.code === e.target.value);
                          updateNodeData({ positionCode: e.target.value, assigneeLabel: p ? `岗位: ${p.name}` : '' });
                        }}
                      >
                        <option value="">请选择岗位</option>
                        {positions.map((p) => <option key={p.id} value={p.code}>{p.name}</option>)}
                      </select>
                    </div>
                  )}
                  {String(activeNode.data?.assigneeType) === 'DEPARTMENT' && (
                    <div>
                      <label className="mb-1 block text-xs text-black/65">选择部门</label>
                      <select
                        className="ant-input w-full text-xs"
                        value={String(activeNode.data?.deptId ?? '')}
                        onChange={(e) => {
                          const d = departments.find((x) => x.id === e.target.value);
                          updateNodeData({ deptId: e.target.value, assigneeLabel: d ? `部门: ${d.name}` : '' });
                        }}
                      >
                        <option value="">请选择部门</option>
                        {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
                      </select>
                    </div>
                  )}
                  {String(activeNode.data?.assigneeType) === 'FORM_FIELD' && (
                    <div>
                      <label className="mb-1 block text-xs text-black/65">表单/变量字段名</label>
                      <input
                        className="ant-input w-full font-mono text-xs"
                        value={String(activeNode.data?.assigneeFieldKey ?? '')}
                        onChange={(e) =>
                          updateNodeData({
                            assigneeFieldKey: e.target.value,
                            assigneeLabel: e.target.value ? `字段: ${e.target.value}` : '',
                          })
                        }
                        placeholder="如 approver_id 或 manager_username"
                      />
                    </div>
                  )}
                </>
              )}
              {activeNode.type !== 'start' && (
                <Button variant="danger" size="sm" block icon={<Trash2 className="h-3.5 w-3.5" />} onClick={deleteSelectedNode}>
                  删除此节点
                </Button>
              )}
            </div>
          ) : activeEdge ? (
            <div className="space-y-3">
              <div>
                <label className="mb-1 block text-xs text-black/65">分支条件表达式</label>
                <input
                  className="ant-input w-full font-mono text-xs"
                  value={String((activeEdge.data as Record<string, unknown>)?.condition ?? activeEdge.label ?? '')}
                  onChange={(e) => updateEdgeCondition(e.target.value)}
                  placeholder="例如 amount >= 5000 或 default"
                />
                <p className="mt-1.5 text-[11px] text-black/45">支持 &gt;=、&lt;=、==、!=、&gt;、&lt; 以及 default 默认分支。</p>
              </div>
              <Button
                variant="danger"
                size="sm"
                block
                icon={<Trash2 className="h-3.5 w-3.5" />}
                onClick={() => {
                  setEdges((eds) => eds.filter((e) => e.id !== selectedEdgeId));
                  setSelectedEdgeId(null);
                }}
              >
                删除此连线
              </Button>
            </div>
          ) : (
            <div className="space-y-2 py-8 text-center text-xs text-black/40">
              <div>点击画布中的任意节点或连线</div>
              <div>即可在此配置审批人、会签模式或条件规则</div>
            </div>
          )}
        </div>
      </div>

      <ModalDialog open={createOpen} title="新增流程定义" onClose={() => setCreateOpen(false)}>
        <form className="space-y-3" onSubmit={handleCreateDef}>
          <div>
            <label className="tian-required mb-1 block text-xs font-medium text-black/75">流程编码</label>
            <input className="ant-input w-full font-mono" required value={newKey} onChange={(e) => setNewKey(e.target.value)} placeholder="如 purchase_approval" />
          </div>
          <div>
            <label className="tian-required mb-1 block text-xs font-medium text-black/75">流程名称</label>
            <input className="ant-input w-full" required value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="如 采购审批流程" />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="default" size="sm" onClick={() => setCreateOpen(false)}>取消</Button>
            <Button type="submit" variant="primary" size="sm">创建并打开画布</Button>
          </div>
        </form>
      </ModalDialog>

      <ModalDialog open={startOpen} title={`发起流程实例：${selectedDef?.name ?? ''}`} onClose={() => setStartOpen(false)}>
        <form className="space-y-3" onSubmit={handleStartInstance}>
          <div>
            <label className="tian-required mb-1 block text-xs font-medium text-black/75">审批标题</label>
            <input className="ant-input w-full" required value={startTitle} onChange={(e) => setStartTitle(e.target.value)} />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-black/75">条件路由变量 (JSON)</label>
            <textarea rows={3} className="ant-input w-full font-mono text-xs" value={startVars} onChange={(e) => setStartVars(e.target.value)} />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="default" size="sm" onClick={() => setStartOpen(false)}>取消</Button>
            <Button type="submit" variant="primary" size="sm">立即发起</Button>
          </div>
        </form>
      </ModalDialog>
    </div>
  );
};
