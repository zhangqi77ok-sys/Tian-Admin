import React, { useCallback, useEffect, useState } from 'react';
import { Check, RefreshCw, Undo2, X } from 'lucide-react';
import { ModalDialog } from '../components/ModalDialog';
import { Button } from '../components/ui/Button';
import { ProTable, type ProColumn } from '../components/ui/ProTable';
import { StatusTag } from '../components/ui/StatusTag';
import { useApp } from '../context/AppContext';
import { apiClient } from '../lib/apiClient';

interface WfTaskItem {
  id: string;
  instance_id: string;
  node_id: string;
  node_name: string;
  assignee_id: string;
  assignee_name: string | null;
  approval_mode: string;
  status: string;
  action_comment: string | null;
  created_at: string;
  completed_at: string | null;
  instance_title: string | null;
  wf_key: string | null;
  wf_version: number | null;
}

interface WfInstanceItem {
  id: string;
  wf_key: string;
  wf_version: number;
  title: string;
  status: string;
  current_node_ids: string[];
  started_at: string;
  finished_at: string | null;
  tasks: WfTaskItem[];
}

export const WorkflowTasksPage: React.FC = () => {
  const { session } = useApp();
  const [tab, setTab] = useState<'todo' | 'done' | 'instances'>('todo');
  const [todo, setTodo] = useState<WfTaskItem[]>([]);
  const [done, setDone] = useState<WfTaskItem[]>([]);
  const [instances, setInstances] = useState<WfInstanceItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [actionTask, setActionTask] = useState<{ task: WfTaskItem; action: 'APPROVE' | 'REJECT' } | null>(null);
  const [comment, setComment] = useState('');
  const [feedback, setFeedback] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [tRes, dRes, iRes] = await Promise.all([
        apiClient.get<WfTaskItem[]>('/iam-api/api/v1/workflows/tasks/todo'),
        apiClient.get<WfTaskItem[]>('/iam-api/api/v1/workflows/tasks/done'),
        apiClient.get<WfInstanceItem[]>('/iam-api/api/v1/workflows/instances'),
      ]);
      setTodo(tRes.data);
      setDone(dRes.data);
      setInstances(iRes.data);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const submitAction = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!actionTask || !session) return;
    await apiClient.post(`/iam-api/api/v1/workflows/tasks/${actionTask.task.id}/action`, {
      actor_id: session.user_id,
      action: actionTask.action,
      comment: comment.trim() || (actionTask.action === 'APPROVE' ? '同意' : '驳回'),
    });
    setFeedback(actionTask.action === 'APPROVE' ? '审批已通过，流程已自动推进。' : '审批已驳回并终止。');
    setActionTask(null);
    setComment('');
    void loadData();
  };

  const handleWithdraw = async (instanceId: string) => {
    if (!session) return;
    await apiClient.post(`/iam-api/api/v1/workflows/instances/${instanceId}/withdraw`, {
      actor_id: session.user_id,
      comment: '发起人主动撤回',
    });
    setFeedback('流程实例已撤回。');
    void loadData();
  };

  const taskColumns: ProColumn<WfTaskItem>[] = [
    { key: 'title', title: '审批标题', render: (r) => r.instance_title || r.instance_id },
    { key: 'node', title: '当前节点', render: (r) => `${r.node_name} (${r.approval_mode === 'AND_SIGN' ? '会签' : '或签'})` },
    { key: 'wf', title: '流程版本', render: (r) => <span className="font-mono text-xs">{r.wf_key} v{r.wf_version}</span> },
    { key: 'assignee', title: '处理人', render: (r) => r.assignee_name || r.assignee_id },
    {
      key: 'status',
      title: '状态',
      render: (r) => (
        <StatusTag tone={r.status === 'PENDING' ? 'orange' : r.status === 'APPROVED' ? 'green' : 'red'}>
          {r.status === 'PENDING' ? '待审批' : r.status === 'APPROVED' ? '已同意' : '已驳回'}
        </StatusTag>
      ),
    },
    ...(tab === 'todo'
      ? [
          {
            key: 'actions',
            title: '操作',
            render: (r: WfTaskItem) => (
              <div className="flex items-center gap-2.5">
                <Button
                  variant="link-success"
                  size="xs"
                  icon={<Check className="h-3.5 w-3.5" />}
                  onClick={() => setActionTask({ task: r, action: 'APPROVE' })}
                >
                  同意
                </Button>
                <Button
                  variant="link-danger"
                  size="xs"
                  icon={<X className="h-3.5 w-3.5" />}
                  onClick={() => setActionTask({ task: r, action: 'REJECT' })}
                >
                  驳回
                </Button>
              </div>
            ),
          },
        ]
      : [{ key: 'comment', title: '处理意见', render: (r: WfTaskItem) => r.action_comment || '-' }]),
  ];

  const instColumns: ProColumn<WfInstanceItem>[] = [
    { key: 'title', title: '实例标题', render: (r) => r.title },
    { key: 'wf', title: '冻结版本', render: (r) => <span className="font-mono text-xs">{r.wf_key} v{r.wf_version}</span> },
    {
      key: 'status',
      title: '状态',
      render: (r) => (
        <StatusTag tone={r.status === 'RUNNING' ? 'blue' : r.status === 'APPROVED' ? 'green' : r.status === 'WITHDRAWN' ? 'default' : 'red'}>
          {r.status === 'RUNNING' ? '流转中' : r.status === 'APPROVED' ? '已通过' : r.status === 'WITHDRAWN' ? '已撤回' : '已驳回'}
        </StatusTag>
      ),
    },
    { key: 'tasks', title: '审批轨迹', render: (r) => `${r.tasks.length} 条记录` },
    {
      key: 'actions',
      title: '操作',
      render: (r) =>
        r.status === 'RUNNING' ? (
          <Button
            variant="link-warning"
            size="xs"
            icon={<Undo2 className="h-3 w-3" />}
            onClick={() => void handleWithdraw(r.id)}
          >
            撤回
          </Button>
        ) : (
          <span className="text-xs text-black/35">已结束</span>
        ),
    },
  ];

  return (
    <div className="space-y-3.5">
      <div className="ant-card flex flex-wrap items-center justify-between gap-2 px-4 py-3">
        <div className="flex items-center gap-2">
          <Button variant={tab === 'todo' ? 'primary' : 'ghost'} size="md" onClick={() => setTab('todo')}>
            我的待办 ({todo.length})
          </Button>
          <Button variant={tab === 'done' ? 'primary' : 'ghost'} size="md" onClick={() => setTab('done')}>
            我的已办 ({done.length})
          </Button>
          <Button variant={tab === 'instances' ? 'primary' : 'ghost'} size="md" onClick={() => setTab('instances')}>
            全部实例 ({instances.length})
          </Button>
        </div>
        <Button variant="default" size="sm" icon={<RefreshCw className="h-3.5 w-3.5" />} onClick={() => void loadData()}>
          刷新
        </Button>
      </div>

      {feedback && (
        <div className="rounded border border-blue-200 bg-blue-50 px-3 py-2 text-xs text-blue-700 flex justify-between">
          <span>{feedback}</span>
          <button type="button" onClick={() => setFeedback(null)} className="text-blue-500">关闭</button>
        </div>
      )}

      {tab === 'instances' ? (
        <ProTable title="流程实例（每个实例发起时冻结 DSL 版本快照）" columns={instColumns} data={instances} rowKey={(r) => r.id} loading={loading} />
      ) : (
        <ProTable title={tab === 'todo' ? '待审批任务' : '已办结任务'} columns={taskColumns} data={tab === 'todo' ? todo : done} rowKey={(r) => r.id} loading={loading} />
      )}

      <ModalDialog
        open={actionTask !== null}
        title={actionTask?.action === 'APPROVE' ? '同意审批' : '驳回审批'}
        onClose={() => setActionTask(null)}
      >
        <form className="space-y-3" onSubmit={submitAction}>
          <div className="text-xs text-black/65">
            审批节点：<strong>{actionTask?.task.node_name}</strong>（{actionTask?.task.instance_title}）
          </div>
          <div>
            <label className="tian-required mb-1 block text-xs font-medium text-black/75">处理意见</label>
            <textarea rows={3} className="ant-input w-full" required value={comment} onChange={(e) => setComment(e.target.value)} placeholder="请填写审批意见" />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="default" size="sm" onClick={() => setActionTask(null)}>取消</Button>
            <Button type="submit" variant={actionTask?.action === 'REJECT' ? 'danger' : 'primary'} size="sm">确认提交</Button>
          </div>
        </form>
      </ModalDialog>
    </div>
  );
};
