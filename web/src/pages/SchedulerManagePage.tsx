import React, { useCallback, useEffect, useState } from 'react';
import { Clock, Play, Plus, Power, RefreshCw } from 'lucide-react';
import { ModalDialog } from '../components/ModalDialog';
import { Button } from '../components/ui/Button';
import { StatusTag } from '../components/ui/StatusTag';
import { apiClient } from '../lib/apiClient';

interface ScheduledJob {
  job_id: string;
  name: string;
  cron_expr: string | null;
  task_name: string;
  fanout_all_tenants: boolean;
  fanout_batch_size: number;
  enabled: boolean;
}

interface JobRunAudit {
  run_id: string;
  job_id: string;
  replica_id: string;
  status: string;
  batches_dispatched: number;
  tenants_dispatched: number;
  started_at: string;
}

export const SchedulerManagePage: React.FC = () => {
  const [jobs, setJobs] = useState<ScheduledJob[]>([]);
  const [runs, setRuns] = useState<JobRunAudit[]>([]);
  const [loading, setLoading] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const [name, setName] = useState('每日租户配额重置');
  const [cronExpr, setCronExpr] = useState('0 0 * * *');
  const [taskName, setTaskName] = useState('quota.daily_reset');
  const [fanoutAll, setFanoutAll] = useState(true);
  const [batchSize, setBatchSize] = useState('100');

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [jRes, rRes] = await Promise.all([
        apiClient.request<ScheduledJob[]>('/scheduler-api/api/v1/scheduler/jobs'),
        apiClient.request<JobRunAudit[]>('/scheduler-api/api/v1/scheduler/runs'),
      ]);
      setJobs(jRes.data || []);
      setRuns(rRes.data || []);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const handleCreate = async () => {
    await apiClient.request('/scheduler-api/api/v1/scheduler/jobs', {
      method: 'POST',
      body: {
        name: name.trim(),
        cron_expr: cronExpr.trim(),
        task_name: taskName.trim(),
        fanout_all_tenants: fanoutAll,
        fanout_batch_size: Number(batchSize) || 100,
      },
    });
    setCreateOpen(false);
    setNotice(`定时任务「${name}」已创建`);
    await loadData();
  };

  const handleToggle = async (job: ScheduledJob) => {
    await apiClient.request(`/scheduler-api/api/v1/scheduler/jobs/${job.job_id}/toggle?enabled=${!job.enabled}`, {
      method: 'POST',
    });
    await loadData();
  };

  const handleTrigger = async (job: ScheduledJob) => {
    const res = await apiClient.request<JobRunAudit>(`/scheduler-api/api/v1/scheduler/jobs/${job.job_id}/trigger`, {
      method: 'POST',
      body: {
        replica_id: 'console-manual',
        active_tenant_ids: job.fanout_all_tenants ? ['t_group', 't_plant_1', 't_plant_2'] : [],
      },
    });
    setNotice(`任务已触发：状态=${res.data.status}，分发批次=${res.data.batches_dispatched}，覆盖租户=${res.data.tenants_dispatched}`);
    await loadData();
  };

  return (
    <div className="space-y-4">
      <div className="ant-card flex flex-wrap items-center justify-between gap-3 p-4">
        <div>
          <h1 className="flex items-center gap-2 text-base font-semibold text-black/88">
            <Clock className="h-4 w-4 text-blue-600" />
            分布式定时任务调度（Temporal + 租约锁防重）
          </h1>
          <p className="mt-0.5 text-xs text-black/55">
            支持多副本防重复触发、万级租户分片扇出至 Taskiq 公平队列与完整运行审计
          </p>
        </div>
        <div className="flex gap-2">
          <Button variant="primary" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateOpen(true)}>
            新建定时任务
          </Button>
          <Button icon={<RefreshCw className="h-3.5 w-3.5" />} loading={loading} onClick={loadData}>
            刷新
          </Button>
        </div>
      </div>

      {notice && (
        <div className="rounded border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800">
          {notice}
        </div>
      )}

      <div className="ant-card p-4">
        <h2 className="mb-3 text-sm font-medium">任务列表</h2>
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-xs">
            <thead>
              <tr className="border-b border-black/10 text-black/60">
                <th className="py-2 pr-3">任务名称</th>
                <th className="py-2 pr-3">Cron 表达式</th>
                <th className="py-2 pr-3">执行 Handler</th>
                <th className="py-2 pr-3">全租户扇出</th>
                <th className="py-2 pr-3">状态</th>
                <th className="py-2">操作</th>
              </tr>
            </thead>
            <tbody>
              {jobs.length === 0 ? (
                <tr>
                  <td colSpan={6} className="py-6 text-center text-black/45">
                    暂无定时任务，点击“新建定时任务”添加。
                  </td>
                </tr>
              ) : (
                jobs.map((j) => (
                  <tr key={j.job_id} className="border-b border-black/5">
                    <td className="py-2 pr-3 font-medium">{j.name}</td>
                    <td className="py-2 pr-3 font-mono">{j.cron_expr || '-'}</td>
                    <td className="py-2 pr-3 font-mono">{j.task_name}</td>
                    <td className="py-2 pr-3">
                      {j.fanout_all_tenants ? `是（每批 ${j.fanout_batch_size} 租户）` : '单任务'}
                    </td>
                    <td className="py-2 pr-3">
                      <StatusTag tone={j.enabled ? 'green' : 'default'}>
                        {j.enabled ? 'ENABLED' : 'PAUSED'}
                      </StatusTag>
                    </td>
                    <td className="flex gap-2 py-2">
                      <Button size="sm" icon={<Play className="h-3 w-3" />} disabled={!j.enabled} onClick={() => handleTrigger(j)}>
                        立即触发
                      </Button>
                      <Button size="sm" icon={<Power className="h-3 w-3" />} onClick={() => handleToggle(j)}>
                        {j.enabled ? '暂停' : '恢复'}
                      </Button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      <div className="ant-card p-4">
        <h2 className="mb-3 text-sm font-medium">最近执行审计</h2>
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-xs">
            <thead>
              <tr className="border-b border-black/10 text-black/60">
                <th className="py-2 pr-3">Run ID</th>
                <th className="py-2 pr-3">调度节点</th>
                <th className="py-2 pr-3">结果</th>
                <th className="py-2 pr-3">分片批次</th>
                <th className="py-2">覆盖租户数</th>
              </tr>
            </thead>
            <tbody>
              {runs.length === 0 ? (
                <tr>
                  <td colSpan={5} className="py-4 text-center text-black/45">
                    暂无执行记录
                  </td>
                </tr>
              ) : (
                runs.slice(0, 15).map((r) => (
                  <tr key={r.run_id} className="border-b border-black/5">
                    <td className="py-2 pr-3 font-mono">{r.run_id.slice(0, 8)}</td>
                    <td className="py-2 pr-3 font-mono">{r.replica_id}</td>
                    <td className="py-2 pr-3">
                      <StatusTag tone={r.status === 'SUCCEEDED' ? 'green' : 'orange'}>
                        {r.status}
                      </StatusTag>
                    </td>
                    <td className="py-2 pr-3">{r.batches_dispatched}</td>
                    <td className="py-2">{r.tenants_dispatched}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      <ModalDialog open={createOpen} onClose={() => setCreateOpen(false)} title="新建分布式定时任务">
        <div className="space-y-3 text-xs">
          <label className="block">
            <span className="tian-required mb-1 block">任务名称</span>
            <input className="ant-input w-full" value={name} onChange={(e) => setName(e.target.value)} />
          </label>
          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="tian-required mb-1 block">Cron 表达式</span>
              <input className="ant-input w-full font-mono" value={cronExpr} onChange={(e) => setCronExpr(e.target.value)} />
            </label>
            <label className="block">
              <span className="tian-required mb-1 block">执行 Task Handler</span>
              <input className="ant-input w-full font-mono" value={taskName} onChange={(e) => setTaskName(e.target.value)} />
            </label>
          </div>
          <div className="flex items-center justify-between rounded border border-black/10 p-2.5">
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={fanoutAll} onChange={(e) => setFanoutAll(e.target.checked)} />
              <span>启用全租户分片扇出（Fan-out）</span>
            </label>
            <input
              className="ant-input w-24"
              value={batchSize}
              onChange={(e) => setBatchSize(e.target.value)}
              disabled={!fanoutAll}
              placeholder="每批租户数"
            />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button onClick={() => setCreateOpen(false)}>取消</Button>
            <Button variant="primary" onClick={handleCreate}>
              创建任务
            </Button>
          </div>
        </div>
      </ModalDialog>
    </div>
  );
};
