import React, { useCallback, useEffect, useState } from 'react';
import { Activity, AlertTriangle, Cpu, Plus, Radio, Trash2, Wifi } from 'lucide-react';
import { ModalDialog } from '../components/ModalDialog';
import { Button } from '../components/ui/Button';
import { ProTable, type ProColumn } from '../components/ui/ProTable';
import { SearchCard } from '../components/ui/SearchCard';
import { StatusTag } from '../components/ui/StatusTag';
import { useApp } from '../context/AppContext';
import { apiClient } from '../lib/apiClient';

interface IoTDevice {
  id: string;
  device_code: string;
  name: string;
  category: string;
  protocol: string;
  location: string | null;
  status: string;
  is_enabled: boolean;
  last_seen_at: string | null;
}

interface IoTTelemetry {
  id: string;
  device_id: string;
  device_code: string | null;
  device_name: string | null;
  metric_key: string;
  metric_value: string;
  unit: string | null;
  is_alarm: boolean;
  recorded_at: string;
}

interface IoTSummary {
  total_devices: number;
  online_devices: number;
  offline_devices: number;
  alarm_count: number;
  telemetry_count: number;
}

export const IotManagePage: React.FC = () => {
  const { notifySuccess } = useApp();
  const [subTab, setSubTab] = useState<'devices' | 'telemetry'>('devices');
  const [summary, setSummary] = useState<IoTSummary | null>(null);
  const [devices, setDevices] = useState<IoTDevice[]>([]);
  const [telemetry, setTelemetry] = useState<IoTTelemetry[]>([]);
  const [loading, setLoading] = useState(false);

  const [kw, setKw] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [protocolFilter, setProtocolFilter] = useState('');
  const [alarmOnly, setAlarmOnly] = useState(false);

  const [createOpen, setCreateOpen] = useState(false);
  const [deviceCode, setDeviceCode] = useState('');
  const [deviceName, setDeviceName] = useState('');
  const [category, setCategory] = useState('SENSOR');
  const [protocol, setProtocol] = useState('MQTT');
  const [location, setLocation] = useState('');
  const [saving, setSaving] = useState(false);

  const [reportTarget, setReportTarget] = useState<IoTDevice | null>(null);
  const [metricKey, setMetricKey] = useState('temperature');
  const [metricValue, setMetricValue] = useState('26.5');
  const [metricUnit, setMetricUnit] = useState('°C');
  const [isAlarm, setIsAlarm] = useState(false);

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const qs = new URLSearchParams();
      if (kw.trim()) qs.set('keyword', kw.trim());
      if (statusFilter) qs.set('status', statusFilter);
      if (protocolFilter) qs.set('protocol', protocolFilter);
      const tQs = alarmOnly ? '?alarm_only=true&limit=100' : '?limit=100';
      const [sRes, dRes, tRes] = await Promise.all([
        apiClient.get<IoTSummary>('/iot-api/api/v1/iot/summary', { operationName: 'GET /iot/summary' }),
        apiClient.get<IoTDevice[]>(`/iot-api/api/v1/iot/devices?${qs.toString()}`, {
          operationName: 'GET /iot/devices',
        }),
        apiClient.get<IoTTelemetry[]>(`/iot-api/api/v1/iot/telemetry${tQs}`, {
          operationName: 'GET /iot/telemetry',
        }),
      ]);
      setSummary(sRes.data);
      setDevices(dRes.data);
      setTelemetry(tRes.data);
    } finally {
      setLoading(false);
    }
  }, [kw, statusFilter, protocolFilter, alarmOnly]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      await apiClient.post('/iot-api/api/v1/iot/devices', {
        device_code: deviceCode.trim(),
        name: deviceName.trim(),
        category,
        protocol,
        location: location.trim() || null,
      });
      setCreateOpen(false);
      setDeviceCode('');
      setDeviceName('');
      setLocation('');
      notifySuccess('已注册新 IoT 设备（经由 APISIX → Nacos → iot-service）');
      await loadAll();
    } finally {
      setSaving(false);
    }
  };

  const handleReport = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!reportTarget) return;
    await apiClient.post(`/iot-api/api/v1/iot/devices/${reportTarget.id}/telemetry`, {
      metric_key: metricKey.trim(),
      metric_value: metricValue.trim(),
      unit: metricUnit.trim() || null,
      is_alarm: isAlarm,
    });
    setReportTarget(null);
    notifySuccess(`已上报「${reportTarget.name}」遥测数据`);
    await loadAll();
  };

  const handleDelete = async (d: IoTDevice) => {
    if (!window.confirm(`确定删除设备「${d.name}」吗？`)) return;
    await apiClient.delete(`/iot-api/api/v1/iot/devices/${d.id}`);
    notifySuccess(`已删除设备「${d.name}」`);
    await loadAll();
  };

  const devColumns: ProColumn<IoTDevice>[] = [
    {
      key: 'name',
      title: '设备名称 / 编码',
      render: (r) => (
        <div>
          <div className="font-medium text-black/88">{r.name}</div>
          <div className="font-mono text-[11px] text-black/45">{r.device_code}</div>
        </div>
      ),
    },
    { key: 'category', title: '类型', render: (r) => <StatusTag tone="default">{r.category}</StatusTag> },
    { key: 'protocol', title: '协议', render: (r) => <StatusTag tone="blue">{r.protocol}</StatusTag> },
    { key: 'location', title: '安装位置', render: (r) => <span className="text-xs text-black/70">{r.location || '-'}</span> },
    {
      key: 'status',
      title: '状态',
      render: (r) => (
        <StatusTag tone={r.status === 'ONLINE' ? 'green' : r.status === 'ALARM' ? 'red' : 'orange'}>
          {r.status === 'ONLINE' ? '在线' : r.status === 'ALARM' ? '告警' : '离线'}
        </StatusTag>
      ),
    },
    {
      key: 'actions',
      title: '操作',
      render: (r) => (
        <div className="flex items-center gap-2.5">
          <Button variant="link" size="xs" icon={<Radio className="h-3 w-3" />} onClick={() => setReportTarget(r)}>
            模拟上报
          </Button>
          <Button variant="link-danger" size="xs" icon={<Trash2 className="h-3 w-3" />} onClick={() => void handleDelete(r)}>
            删除
          </Button>
        </div>
      ),
    },
  ];

  const teleColumns: ProColumn<IoTTelemetry>[] = [
    {
      key: 'device',
      title: '设备',
      render: (r) => (
        <div>
          <div className="text-xs font-medium text-black/85">{r.device_name || r.device_id}</div>
          <div className="font-mono text-[10px] text-black/45">{r.device_code}</div>
        </div>
      ),
    },
    { key: 'metric', title: '指标', render: (r) => <span className="font-mono text-xs">{r.metric_key}</span> },
    {
      key: 'value',
      title: '数值',
      render: (r) => (
        <span className={`font-mono text-xs font-semibold ${r.is_alarm ? 'text-red-600' : 'text-black/85'}`}>
          {r.metric_value} {r.unit || ''}
        </span>
      ),
    },
    {
      key: 'alarm',
      title: '级别',
      render: (r) => <StatusTag tone={r.is_alarm ? 'red' : 'green'}>{r.is_alarm ? '告警' : '正常'}</StatusTag>,
    },
    {
      key: 'time',
      title: '上报时间',
      render: (r) => <span className="font-mono text-[11px] text-black/55">{r.recorded_at.slice(0, 19).replace('T', ' ')}</span>,
    },
  ];

  return (
    <div className="space-y-3.5">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <div className="ant-card flex items-center justify-between px-4 py-3">
          <div>
            <div className="text-xs text-black/50">设备总数</div>
            <div className="mt-1 text-2xl font-semibold text-black/88">{summary?.total_devices ?? 0}</div>
          </div>
          <Cpu className="h-8 w-8 text-[var(--brand-primary)]/70" />
        </div>
        <div className="ant-card flex items-center justify-between px-4 py-3">
          <div>
            <div className="text-xs text-black/50">在线设备</div>
            <div className="mt-1 text-2xl font-semibold text-emerald-600">{summary?.online_devices ?? 0}</div>
          </div>
          <Wifi className="h-8 w-8 text-emerald-500/70" />
        </div>
        <div className="ant-card flex items-center justify-between px-4 py-3">
          <div>
            <div className="text-xs text-black/50">告警记录</div>
            <div className="mt-1 text-2xl font-semibold text-red-600">{summary?.alarm_count ?? 0}</div>
          </div>
          <AlertTriangle className="h-8 w-8 text-red-500/70" />
        </div>
        <div className="ant-card flex items-center justify-between px-4 py-3">
          <div>
            <div className="text-xs text-black/50">遥测总条数</div>
            <div className="mt-1 text-2xl font-semibold text-blue-600">{summary?.telemetry_count ?? 0}</div>
          </div>
          <Activity className="h-8 w-8 text-blue-500/70" />
        </div>
      </div>

      <div className="ant-card flex items-center justify-between px-4 py-2.5">
        <div className="flex items-center gap-1.5">
          <Button variant={subTab === 'devices' ? 'primary' : 'ghost'} size="md" onClick={() => setSubTab('devices')}>
            设备台账 ({devices.length})
          </Button>
          <Button variant={subTab === 'telemetry' ? 'primary' : 'ghost'} size="md" onClick={() => setSubTab('telemetry')}>
            遥测与告警 ({telemetry.length})
          </Button>
        </div>
        <span className="text-[11px] text-black/45">独立微服务：iot-service (:8002) · APISIX → Nacos</span>
      </div>

      {subTab === 'devices' ? (
        <div className="space-y-3">
          <SearchCard
            onReset={() => {
              setKw('');
              setStatusFilter('');
              setProtocolFilter('');
            }}
          >
            <input
              className="ant-input h-8 w-52 px-2.5 text-xs"
              value={kw}
              onChange={(e) => setKw(e.target.value)}
              placeholder="搜索设备名称 / 编码 / 位置"
            />
            <select className="ant-input h-8 w-28 px-2 text-xs" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
              <option value="">全部状态</option>
              <option value="ONLINE">在线</option>
              <option value="ALARM">告警</option>
              <option value="OFFLINE">离线</option>
            </select>
            <select className="ant-input h-8 w-32 px-2 text-xs" value={protocolFilter} onChange={(e) => setProtocolFilter(e.target.value)}>
              <option value="">全部协议</option>
              <option value="MQTT">MQTT</option>
              <option value="HTTP">HTTP</option>
              <option value="MODBUS_TCP">MODBUS_TCP</option>
            </select>
          </SearchCard>
          <ProTable
            title="物联网设备台账"
            columns={devColumns}
            data={devices}
            rowKey={(r) => r.id}
            loading={loading}
            onRefresh={() => void loadAll()}
            toolbarRight={
              <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateOpen(true)}>
                新增设备
              </Button>
            }
          />
        </div>
      ) : (
        <ProTable
          title="遥测与告警流水"
          columns={teleColumns}
          data={telemetry}
          rowKey={(r) => r.id}
          loading={loading}
          onRefresh={() => void loadAll()}
          toolbarRight={
            <label className="inline-flex items-center gap-1.5 text-xs text-black/70">
              <input type="checkbox" checked={alarmOnly} onChange={(e) => setAlarmOnly(e.target.checked)} />
              仅看告警
            </label>
          }
        />
      )}

      <ModalDialog open={createOpen} onClose={() => setCreateOpen(false)} title="注册新 IoT 设备" maxWidthClass="max-w-lg">
        <form onSubmit={handleCreate} className="space-y-3 text-xs">
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="tian-required mb-1 block font-medium text-black/75">设备编码</label>
              <input required className="ant-input h-9 w-full px-2.5 font-mono" value={deviceCode} onChange={(e) => setDeviceCode(e.target.value)} placeholder="如 IOT-GAS-003" />
            </div>
            <div>
              <label className="tian-required mb-1 block font-medium text-black/75">设备名称</label>
              <input required className="ant-input h-9 w-full px-2.5" value={deviceName} onChange={(e) => setDeviceName(e.target.value)} placeholder="如 可燃气体监测仪" />
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block font-medium text-black/75">设备类型</label>
              <select className="ant-input h-9 w-full px-2" value={category} onChange={(e) => setCategory(e.target.value)}>
                <option value="SENSOR">SENSOR（传感器）</option>
                <option value="METER">METER（仪表）</option>
                <option value="GATEWAY">GATEWAY（网关）</option>
                <option value="CAMERA">CAMERA（摄像头）</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block font-medium text-black/75">接入协议</label>
              <select className="ant-input h-9 w-full px-2" value={protocol} onChange={(e) => setProtocol(e.target.value)}>
                <option value="MQTT">MQTT</option>
                <option value="HTTP">HTTP</option>
                <option value="MODBUS_TCP">MODBUS_TCP</option>
              </select>
            </div>
          </div>
          <div>
            <label className="mb-1 block font-medium text-black/75">安装位置</label>
            <input className="ant-input h-9 w-full px-2.5" value={location} onChange={(e) => setLocation(e.target.value)} placeholder="如 B栋 3F 配电间" />
          </div>
          <div className="flex justify-end gap-2 border-t border-[#f0f0f0] pt-3">
            <Button variant="default" size="md" onClick={() => setCreateOpen(false)}>取消</Button>
            <Button type="submit" variant="primary" size="md" loading={saving}>保存</Button>
          </div>
        </form>
      </ModalDialog>

      <ModalDialog open={reportTarget !== null} onClose={() => setReportTarget(null)} title={`模拟遥测上报 — ${reportTarget?.name || ''}`} maxWidthClass="max-w-md">
        <form onSubmit={handleReport} className="space-y-3 text-xs">
          <div className="grid grid-cols-3 gap-2">
            <div>
              <label className="tian-required mb-1 block font-medium text-black/75">指标名</label>
              <input required className="ant-input h-9 w-full px-2 font-mono" value={metricKey} onChange={(e) => setMetricKey(e.target.value)} />
            </div>
            <div>
              <label className="tian-required mb-1 block font-medium text-black/75">数值</label>
              <input required className="ant-input h-9 w-full px-2 font-mono" value={metricValue} onChange={(e) => setMetricValue(e.target.value)} />
            </div>
            <div>
              <label className="mb-1 block font-medium text-black/75">单位</label>
              <input className="ant-input h-9 w-full px-2" value={metricUnit} onChange={(e) => setMetricUnit(e.target.value)} />
            </div>
          </div>
          <label className="inline-flex items-center gap-2 text-black/75">
            <input type="checkbox" checked={isAlarm} onChange={(e) => setIsAlarm(e.target.checked)} />
            标记为告警事件（设备状态将切换为告警）
          </label>
          <div className="flex justify-end gap-2 border-t border-[#f0f0f0] pt-3">
            <Button variant="default" size="md" onClick={() => setReportTarget(null)}>取消</Button>
            <Button type="submit" variant="primary" size="md">上报</Button>
          </div>
        </form>
      </ModalDialog>
    </div>
  );
};
