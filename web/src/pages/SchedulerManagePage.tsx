import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Play, Plus, Power, RefreshCw, Search } from 'lucide-react';
import { ModalDialog } from '../components/ModalDialog';
import { Button } from '../components/ui/Button';
import { StatusTag } from '../components/ui/StatusTag';
import { toast } from '../components/ui/Toast';
import { useDict } from '../context/DictContext';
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
  const { tDict } = useDict();
  const [tab, setTab] = useState<'jobs' | 'runs'>('jobs');
  const [jobs, setJobs] = useState<ScheduledJob[]>([]);
  const [runs, setRuns] = useState<JobRunAudit[]>([]);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [keyword, setKeyword] = useState('');

  const [name, setName] = useState('');
  const [cronExpr, setCronExpr] = useState('0 0 * * *');
  const [taskName, setTaskName] = useState('');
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

  const filteredJobs = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    return kw
      ? jobs.filter((j) => j.name.toLowerCase().includes(kw) || j.task_name.toLowerCase().includes(kw))
      : jobs;
  }, [jobs, keyword]);

  const handleCreate = async () => {
    if (!name.trim() || !taskName.trim()) return;
    setBusyId('create');
    try {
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
      setName('');
      setTaskName('');
      toast.success('任务已创建');
      await loadData();
    } finally {
      setBusyId(null);
    }
  };

  const handleToggle = async (job: ScheduledJob) => {
    setBusyId(`toggle-${job.job_id}`);
    try {
      await apiClient.request(
        `/scheduler-api/api/v1/scheduler/jobs/${job.job_id}/toggle?enabled=${!job.enabled}`,
        { method: 'POST' }
      );
      await loadData();
    } finally {
      setBusyId(null);
    }
  };

  const handleTrigger = async (job: ScheduledJob) => {
    setBusyId(`trigger-${job.job_id}`);
    try {
      const res = await apiClient.request<JobRunAudit>(
        `/scheduler-api/api/v1/scheduler/jobs/${job.job_id}/trigger`,
        {
          method: 'POST',
          body: {
            replica_id: 'console-manual',
            slot_key: `${Date.now()}`,
            active_tenant_ids: job.fanout_all_tenants ? ['t_group', 't_plant_1', 't_plant_2'] : [],
          },
        }
      );
      const st = tDict('scheduler_run_status', res.data.status);
      toast.success(`${st.label} · ${res.data.tenants_dispatched} 租户`);
      await loadData();
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-4">
          <h1 className="text-[16px] font-semibold tracking-tight text-slate-900">定时任务</h1>
          <div className="tian-segmented" role="tablist">
            <button type="button" role="tab" data-active={tab === 'jobs'} className="tian-seg-btn" onClick={() => setTab('jobs')}>
              任务列表
            </button>
            <button type="button" role="tab" data-active={tab === 'runs'} className="tian-seg-btn" onClick={() => setTab('runs')}>
              执行记录
            </button>
          </div>
        </div>
        <div className="flex items-center gap-2">
          {tab === 'jobs' && (
            <div className="relative">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
              <input
                className="ant-input w-48 pl-8 text-xs"
                placeholder="搜索任务"
                value={keyword}
                onChange={(e) => setKeyword(e.target.value)}
              />
            </div>
          )}
          <Button variant="primary" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateOpen(true)}>
            新建任务
          </Button>
          <Button icon={<RefreshCw className="h-3.5 w-3.5" />} loading={loading} onClick={loadData}>
            刷新
          </Button>
        </div>
      </div>

      {tab === 'jobs' && (
        <div className="ant-card overflow-hidden">
          <div className="table-wrapper">
            <table className="tian-table">
              <thead>
                <tr>
                  <th>任务名称</th>
                  <th>Cron</th>
                  <th>处理器</th>
                  <th>扇出批次</th>
                  <th>状态</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {filteredJobs.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="py-10 text-center text-slate-400">
                      暂无数据
                    </td>
                  </tr>
                ) : (
                  filteredJobs.map((j) => {
                    const st = tDict('plugin_status', j.enabled ? 'ENABLED' : 'DISABLED');
                    return (
                      <tr key={j.job_id}>
                        <td className="font-medium">{j.name}</td>
                        <td className="font-mono text-slate-600">{j.cron_expr || '-'}</td>
                        <td className="font-mono text-slate-600">{j.task_name}</td>
                        <td>{j.fanout_all_tenants ? `${j.fanout_batch_size} / 批` : '单租户'}</td>
                        <td>
                          <StatusTag tone={st.tone} dot>
                            {st.label}
                          </StatusTag>
                        </td>
                        <td>
                          <div className="flex gap-2">
                            <Button
                              size="sm"
                              icon={<Play className="h-3 w-3" />}
                              disabled={!j.enabled}
                              loading={busyId === `trigger-${j.job_id}`}
                              onClick={() => handleTrigger(j)}
                            >
                              触发
                            </Button>
                            <Button
                              size="sm"
                              icon={<Power className="h-3 w-3" />}
                              loading={busyId === `toggle-${j.job_id}`}
                              onClick={() => handleToggle(j)}
                            >
                              {j.enabled ? '停用' : '启用'}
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

      {tab === 'runs' && (
        <div className="ant-card overflow-hidden">
          <div className="table-wrapper">
            <table className="tian-table">
              <thead>
                <tr>
                  <th>Run ID</th>
                  <th>执行节点</th>
                  <th>状态</th>
                  <th>批次数</th>
                  <th>覆盖租户</th>
                </tr>
              </thead>
              <tbody>
                {runs.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="py-10 text-center text-slate-400">
                      暂无数据
                    </td>
                  </tr>
                ) : (
                  runs.slice(0, 30).map((r) => {
                    const st = tDict('scheduler_run_status', r.status);
                    return (
                      <tr key={r.run_id}>
                        <td className="font-mono text-slate-500">{r.run_id.slice(0, 8)}</td>
                        <td className="font-mono">{r.replica_id}</td>
                        <td>
                          <StatusTag tone={st.tone} dot>
                            {st.label}
                          </StatusTag>
                        </td>
                        <td>{r.batches_dispatched}</td>
                        <td>{r.tenants_dispatched}</td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <ModalDialog open={createOpen} onClose={() => setCreateOpen(false)} title="新建定时任务">
        <div className="space-y-3 text-xs">
          <label className="block">
            <span className="tian-required mb-1 block text-slate-600">任务名称</span>
            <input className="ant-input w-full" value={name} onChange={(e) => setName(e.target.value)} />
          </label>
          <div className="grid grid-cols-2 gap-3">
            <label className="block">
              <span className="tian-required mb-1 block text-slate-600">Cron 表达式</span>
              <input className="ant-input w-full font-mono" value={cronExpr} onChange={(e) => setCronExpr(e.target.value)} />
            </label>
            <label className="block">
              <span className="tian-required mb-1 block text-slate-600">处理器标识</span>
              <input className="ant-input w-full font-mono" value={taskName} onChange={(e) => setTaskName(e.target.value)} />
            </label>
          </div>
          <div className="flex items-center justify-between rounded-md border border-slate-200 px-3 py-2">
            <label className="flex items-center gap-2 text-slate-700">
              <input type="checkbox" checked={fanoutAll} onChange={(e) => setFanoutAll(e.target.checked)} />
              <span>全租户分片扇出</span>
            </label>
            <input
              className="ant-input w-24"
              value={batchSize}
              onChange={(e) => setBatchSize(e.target.value)}
              disabled={!fanoutAll}
            />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button onClick={() => setCreateOpen(false)}>取消</Button>
            <Button variant="primary" loading={busyId === 'create'} onClick={handleCreate}>
              保存
            </Button>
          </div>
        </div>
      </ModalDialog>
    </div>
  );
};
