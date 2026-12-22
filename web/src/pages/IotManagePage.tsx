import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  Box,
  Cpu,
  Download,
  Plus,
  Power,
  Puzzle,
  Radio,
  Trash2,
  Upload,
  Wifi,
} from 'lucide-react';
import { ModalDialog } from '../components/ModalDialog';
import { TslParamListEditor } from '../components/iot/TslParamEditor';
import { Button } from '../components/ui/Button';
import { ProTable, type ProColumn } from '../components/ui/ProTable';
import { SearchCard } from '../components/ui/SearchCard';
import { StatusTag } from '../components/ui/StatusTag';
import { useApp } from '../context/AppContext';
import { apiClient } from '../lib/apiClient';
import {
  normalizeTslSchema,
  parseTslSchemaJson,
  serializeTslSchema,
  type TslEvent,
  type TslParam,
  type TslService,
} from '../lib/tsl';

interface IoTDevice {
  id: string;
  product_id: string | null;
  device_code: string;
  name: string;
  category: string;
  protocol: string;
  location: string | null;
  status: string;
  is_enabled: boolean;
  shadow_reported?: Record<string, unknown>;
  last_seen_at: string | null;
}

interface IoTPlugin {
  id: string;
  plugin_code: string;
  name: string;
  version: string;
  protocol: string;
  entry_point: string;
  description: string | null;
  config_schema: Record<string, unknown>;
  sha256: string | null;
  status: string;
  created_at: string;
}

type TslProperty = TslParam;

interface IoTProduct {
  id: string;
  product_code: string;
  name: string;
  category: string;
  plugin_id: string | null;
  plugin_name: string | null;
  tsl_schema: {
    properties?: TslProperty[];
    events?: TslEvent[];
    services?: TslService[];
  };
  status: string;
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
  plugin_count: number;
  product_count: number;
}

export const IotManagePage: React.FC = () => {
  const { notifySuccess } = useApp();
  const [subTab, setSubTab] = useState<'devices' | 'plugins' | 'products' | 'telemetry'>('devices');
  const [summary, setSummary] = useState<IoTSummary | null>(null);
  const [devices, setDevices] = useState<IoTDevice[]>([]);
  const [plugins, setPlugins] = useState<IoTPlugin[]>([]);
  const [products, setProducts] = useState<IoTProduct[]>([]);
  const [telemetry, setTelemetry] = useState<IoTTelemetry[]>([]);
  const [loading, setLoading] = useState(false);

  // Filters
  const [kw, setKw] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [protocolFilter, setProtocolFilter] = useState('');
  const [alarmOnly, setAlarmOnly] = useState(false);

  // Plugin upload
  const fileRef = useRef<HTMLInputElement | null>(null);
  const [uploadingPlugin, setUploadingPlugin] = useState(false);
  const [schemaModal, setSchemaModal] = useState<IoTPlugin | null>(null);

  // Device create modal
  const [createOpen, setCreateOpen] = useState(false);
  const [deviceCode, setDeviceCode] = useState('');
  const [deviceName, setDeviceName] = useState('');
  const [deviceProductId, setDeviceProductId] = useState('');
  const [category, setCategory] = useState('SENSOR');
  const [protocol, setProtocol] = useState('MQTT');
  const [location, setLocation] = useState('');
  const [saving, setSaving] = useState(false);

  // Product & TSL modal
  const [prodOpen, setProdOpen] = useState(false);
  const [editingProdId, setEditingProdId] = useState<string | null>(null);
  const [prodCode, setProdCode] = useState('');
  const [prodName, setProdName] = useState('');
  const [prodPluginId, setProdPluginId] = useState('');
  const [tslProps, setTslProps] = useState<TslProperty[]>([
    { code: 'temperature', name: '环境温度', data_type: 'float', unit: '°C', access: 'r', min: -20, max: 40, step: 0.1 },
  ]);
  const [tslEvents, setTslEvents] = useState<TslEvent[]>([
    { code: 'high_temp_alarm', name: '高温告警', level: 'WARN', output_params: [] },
  ]);
  const [tslServices, setTslServices] = useState<TslService[]>([
    { code: 'reboot', name: '远程重启', call_type: 'async', input_params: [], output_params: [] },
  ]);
  const [tslJsonModal, setTslJsonModal] = useState<IoTProduct | null>(null);
  const [mqttTesting, setMqttTesting] = useState(false);
  const tslFileRef = useRef<HTMLInputElement | null>(null);
  const [tslFormError, setTslFormError] = useState('');

  // Telemetry report modal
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
      const [sRes, dRes, pRes, prodRes, tRes] = await Promise.all([
        apiClient.get<IoTSummary>('/iot-api/api/v1/iot/summary'),
        apiClient.get<IoTDevice[]>(`/iot-api/api/v1/iot/devices?${qs.toString()}`),
        apiClient.get<IoTPlugin[]>('/iot-api/api/v1/iot/plugins'),
        apiClient.get<IoTProduct[]>('/iot-api/api/v1/iot/products'),
        apiClient.get<IoTTelemetry[]>(`/iot-api/api/v1/iot/telemetry${tQs}`),
      ]);
      setSummary(sRes.data);
      setDevices(dRes.data);
      setPlugins(pRes.data);
      setProducts(prodRes.data);
      setTelemetry(tRes.data);
    } finally {
      setLoading(false);
    }
  }, [kw, statusFilter, protocolFilter, alarmOnly]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleUploadPlugin = async (file: File | undefined) => {
    if (!file) return;
    setUploadingPlugin(true);
    try {
      const fd = new FormData();
      fd.append('file', file);
      const res = await apiClient.post<IoTPlugin>('/iot-api/api/v1/iot/plugins/upload', fd, {
        operationName: 'POST /iot/plugins/upload',
      });
      notifySuccess(`插件「${res.data.name} v${res.data.version}」校验通过并已启用`);
      await loadAll();
    } finally {
      setUploadingPlugin(false);
      if (fileRef.current) fileRef.current.value = '';
    }
  };

  const handleCreateDevice = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      await apiClient.post('/iot-api/api/v1/iot/devices', {
        device_code: deviceCode.trim(),
        name: deviceName.trim(),
        product_id: deviceProductId || null,
        category,
        protocol,
        location: location.trim() || null,
      });
      setCreateOpen(false);
      setDeviceCode('');
      setDeviceName('');
      setLocation('');
      notifySuccess('已注册新 IoT 设备（独立库 tian_iot_db）');
      await loadAll();
    } finally {
      setSaving(false);
    }
  };

  const openCreateProduct = () => {
    setEditingProdId(null);
    setProdCode('');
    setProdName('');
    setProdPluginId('');
    setTslProps([{ code: 'temperature', name: '环境温度', data_type: 'float', unit: '°C', access: 'r', min: -20, max: 40, step: 0.1 }]);
    setTslEvents([{ code: 'high_temp_alarm', name: '高温告警', level: 'WARN', output_params: [] }]);
    setTslServices([{ code: 'reboot', name: '远程重启', call_type: 'async', input_params: [], output_params: [] }]);
    setTslFormError('');
    setProdOpen(true);
  };

  const openEditProduct = (prod: IoTProduct) => {
    setEditingProdId(prod.id);
    setProdCode(prod.product_code);
    setProdName(prod.name);
    setProdPluginId(prod.plugin_id || '');
    setTslProps(prod.tsl_schema?.properties ?? []);
    setTslEvents(prod.tsl_schema?.events ?? []);
    setTslServices(prod.tsl_schema?.services ?? []);
    setTslFormError('');
    setProdOpen(true);
  };

  const collectTslSchema = () => normalizeTslSchema({
    properties: tslProps.filter((item) => item.code.trim() || item.name.trim()),
    events: tslEvents.filter((item) => item.code.trim() || item.name.trim()),
    services: tslServices.filter((item) => item.code.trim() || item.name.trim()),
  });

  const downloadTsl = (input: unknown, filename: string) => {
    const blob = new Blob([serializeTslSchema(input)], { type: 'application/json;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = `${filename.replace(/[^a-zA-Z0-9._-]/g, '_') || 'tsl'}-tsl.json`;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 0);
  };

  const handleExportCurrentTsl = () => {
    try {
      downloadTsl(collectTslSchema(), prodCode.trim() || 'tsl');
      setTslFormError('');
      notifySuccess('已导出 TSL JSON');
    } catch (error) {
      setTslFormError(error instanceof Error ? error.message : 'TSL 导出失败');
    }
  };

  const handleImportTsl = async (file: File | undefined) => {
    if (!file) return;
    try {
      const schema = parseTslSchemaJson(await file.text());
      setTslProps(schema.properties);
      setTslEvents(schema.events);
      setTslServices(schema.services);
      setTslFormError('');
      notifySuccess(`已导入 TSL JSON（属性 ${schema.properties.length}、事件 ${schema.events.length}、服务 ${schema.services.length}）`);
    } catch (error) {
      setTslFormError(error instanceof Error ? error.message : 'TSL 导入失败');
    } finally {
      if (tslFileRef.current) tslFileRef.current.value = '';
    }
  };

  const handleCreateProduct = async (e: React.FormEvent) => {
    e.preventDefault();
    let tsl_schema;
    try {
      tsl_schema = collectTslSchema();
      setTslFormError('');
    } catch (error) {
      setTslFormError(error instanceof Error ? error.message : 'TSL 校验失败');
      return;
    }

    setSaving(true);
    try {
      if (editingProdId) {
        await apiClient.put(`/iot-api/api/v1/iot/products/${editingProdId}`, {
          name: prodName.trim(),
          plugin_id: prodPluginId || null,
          tsl_schema,
        });
        notifySuccess('已更新产品与物模型（TSL）');
      } else {
        await apiClient.post('/iot-api/api/v1/iot/products', {
          product_code: prodCode.trim(),
          name: prodName.trim(),
          plugin_id: prodPluginId || null,
          tsl_schema,
        });
        notifySuccess('已创建产品与物模型（TSL）');
      }
      setProdOpen(false);
      setEditingProdId(null);
      setProdCode('');
      setProdName('');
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
    notifySuccess(`已上报「${reportTarget.name}」遥测数据并更新设备影子`);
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
    { key: 'protocol', title: '协议', render: (r) => <StatusTag tone="blue">{r.protocol}</StatusTag> },
    {
      key: 'shadow',
      title: '最新影子快照',
      render: (r) => (
        <span className="font-mono text-[11px] text-black/60">
          {r.shadow_reported && Object.keys(r.shadow_reported).length > 0
            ? JSON.stringify(r.shadow_reported)
            : '-'}
        </span>
      ),
    },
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
          <Button
            variant="link-danger"
            size="xs"
            icon={<Trash2 className="h-3 w-3" />}
            onClick={async () => {
              if (!window.confirm(`确定删除设备「${r.name}」吗？`)) return;
              await apiClient.delete(`/iot-api/api/v1/iot/devices/${r.id}`);
              notifySuccess('已删除设备');
              await loadAll();
            }}
          >
            删除
          </Button>
        </div>
      ),
    },
  ];

  const pluginColumns: ProColumn<IoTPlugin>[] = [
    {
      key: 'name',
      title: '插件名称 / 编码',
      render: (r) => (
        <div>
          <div className="font-medium text-black/88">{r.name}</div>
          <div className="font-mono text-[11px] text-black/45">{r.plugin_code} · {r.entry_point}</div>
        </div>
      ),
    },
    { key: 'version', title: '版本', render: (r) => <StatusTag tone="blue">v{r.version}</StatusTag> },
    { key: 'protocol', title: '协议', render: (r) => <StatusTag tone="default">{r.protocol}</StatusTag> },
    {
      key: 'status',
      title: '状态',
      render: (r) => (
        <StatusTag tone={r.status === 'ENABLED' ? 'green' : 'orange'}>
          {r.status === 'ENABLED' ? '已启用' : '已停用'}
        </StatusTag>
      ),
    },
    {
      key: 'actions',
      title: '操作',
      render: (r) => (
        <div className="flex items-center gap-2.5">
          <Button variant="link" size="xs" onClick={() => setSchemaModal(r)}>查看 Schema</Button>
          <Button
            variant="link-warning"
            size="xs"
            icon={<Power className="h-3 w-3" />}
            onClick={async () => {
              await apiClient.post(`/iot-api/api/v1/iot/plugins/${r.id}/toggle`);
              await loadAll();
            }}
          >
            {r.status === 'ENABLED' ? '停用' : '启用'}
          </Button>
          <Button
            variant="link-danger"
            size="xs"
            icon={<Trash2 className="h-3 w-3" />}
            onClick={async () => {
              if (!window.confirm(`确定删除插件「${r.name}」吗？`)) return;
              await apiClient.delete(`/iot-api/api/v1/iot/plugins/${r.id}`);
              await loadAll();
            }}
          >
            删除
          </Button>
        </div>
      ),
    },
  ];

  const prodColumns: ProColumn<IoTProduct>[] = [
    {
      key: 'name',
      title: '产品名称 / 编码',
      render: (r) => (
        <div>
          <div className="font-medium text-black/88">{r.name}</div>
          <div className="font-mono text-[11px] text-black/45">{r.product_code}</div>
        </div>
      ),
    },
    { key: 'plugin', title: '关联插件', render: (r) => <span className="text-xs text-black/70">{r.plugin_name || '未绑定'}</span> },
    {
      key: 'tsl',
      title: '物模型 (TSL)',
      render: (r) => (
        <div className="flex flex-wrap gap-1">
          <StatusTag tone="blue">属性 {r.tsl_schema?.properties?.length ?? 0}</StatusTag>
          <StatusTag tone="orange">事件 {r.tsl_schema?.events?.length ?? 0}</StatusTag>
          <StatusTag tone="green">服务 {r.tsl_schema?.services?.length ?? 0}</StatusTag>
        </div>
      ),
    },
    {
      key: 'props',
      title: '属性预览',
      render: (r) => (
        <span className="text-[11px] text-black/60">
          {(r.tsl_schema?.properties ?? []).map((p) => `${p.name}(${p.code}${p.unit ? ` ${p.unit}` : ''})`).join('、') || '-'}
        </span>
      ),
    },
    {
      key: 'actions',
      title: '操作',
      render: (r) => (
        <div className="flex items-center gap-2">
          <Button variant="link" size="xs" onClick={() => openEditProduct(r)}>编辑</Button>
          <Button variant="link" size="xs" onClick={() => setTslJsonModal(r)}>查看 TSL</Button>
          <Button
            variant="link-danger"
            size="xs"
            icon={<Trash2 className="h-3 w-3" />}
            onClick={async () => {
              if (!window.confirm(`确定删除产品「${r.name}」吗？`)) return;
              await apiClient.delete(`/iot-api/api/v1/iot/products/${r.id}`);
              await loadAll();
            }}
          >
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
    { key: 'alarm', title: '级别', render: (r) => <StatusTag tone={r.is_alarm ? 'red' : 'green'}>{r.is_alarm ? '告警' : '正常'}</StatusTag> },
    { key: 'time', title: '上报时间', render: (r) => <span className="font-mono text-[11px] text-black/55">{r.recorded_at.slice(0, 19).replace('T', ' ')}</span> },
  ];

  return (
    <div className="space-y-3.5">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        <div className="ant-card flex items-center justify-between px-3.5 py-2.5">
          <div><div className="text-[11px] text-black/50">协议插件</div><div className="text-xl font-semibold">{summary?.plugin_count ?? 0}</div></div>
          <Puzzle className="h-6 w-6 text-indigo-500/70" />
        </div>
        <div className="ant-card flex items-center justify-between px-3.5 py-2.5">
          <div><div className="text-[11px] text-black/50">产品物模型</div><div className="text-xl font-semibold">{summary?.product_count ?? 0}</div></div>
          <Box className="h-6 w-6 text-sky-500/70" />
        </div>
        <div className="ant-card flex items-center justify-between px-3.5 py-2.5">
          <div><div className="text-[11px] text-black/50">设备总数</div><div className="text-xl font-semibold">{summary?.total_devices ?? 0}</div></div>
          <Cpu className="h-6 w-6 text-[var(--brand-primary)]/70" />
        </div>
        <div className="ant-card flex items-center justify-between px-3.5 py-2.5">
          <div><div className="text-[11px] text-black/50">在线设备</div><div className="text-xl font-semibold text-emerald-600">{summary?.online_devices ?? 0}</div></div>
          <Wifi className="h-6 w-6 text-emerald-500/70" />
        </div>
        <div className="ant-card flex items-center justify-between px-3.5 py-2.5">
          <div><div className="text-[11px] text-black/50">告警记录</div><div className="text-xl font-semibold text-red-600">{summary?.alarm_count ?? 0}</div></div>
          <AlertTriangle className="h-6 w-6 text-red-500/70" />
        </div>
      </div>

      <div className="ant-card flex flex-wrap items-center justify-between gap-2 px-4 py-2.5">
        <div className="flex flex-wrap items-center gap-1.5">
          <Button variant={subTab === 'devices' ? 'primary' : 'ghost'} size="md" onClick={() => setSubTab('devices')}>设备台账 ({devices.length})</Button>
          <Button variant={subTab === 'plugins' ? 'primary' : 'ghost'} size="md" onClick={() => setSubTab('plugins')}>协议插件 ({plugins.length})</Button>
          <Button variant={subTab === 'products' ? 'primary' : 'ghost'} size="md" onClick={() => setSubTab('products')}>产品与物模型 ({products.length})</Button>
          <Button variant={subTab === 'telemetry' ? 'primary' : 'ghost'} size="md" onClick={() => setSubTab('telemetry')}>遥测与告警 ({telemetry.length})</Button>
        </div>
        <span className="text-[11px] text-black/45">独立库：tian_iot_db · 服务：iot-service (:8002)</span>
      </div>

      {subTab === 'devices' && (
        <div className="space-y-3">
          <SearchCard onReset={() => { setKw(''); setStatusFilter(''); setProtocolFilter(''); }}>
            <input className="ant-input h-8 w-52 px-2.5 text-xs" value={kw} onChange={(e) => setKw(e.target.value)} placeholder="搜索设备名称 / 编码 / 位置" />
            <select className="ant-input h-8 w-28 px-2 text-xs" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
              <option value="">全部状态</option><option value="ONLINE">在线</option><option value="ALARM">告警</option><option value="OFFLINE">离线</option>
            </select>
            <select className="ant-input h-8 w-32 px-2 text-xs" value={protocolFilter} onChange={(e) => setProtocolFilter(e.target.value)}>
              <option value="">全部协议</option><option value="MQTT">MQTT</option><option value="HTTP">HTTP</option><option value="MODBUS_TCP">MODBUS_TCP</option>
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
              <div className="flex items-center gap-2">
                <Button
                  variant="warning"
                  size="sm"
                  loading={mqttTesting}
                  icon={<Radio className="h-3.5 w-3.5" />}
                  onClick={async () => {
                    setMqttTesting(true);
                    try {
                      await apiClient.post('/iot-api/api/v1/iot/mqtt/test-publish', {
                        device_code: 'IOT-TEMP-001',
                        payload: { temperature: 43.2, humidity: 68 },
                      });
                      notifySuccess('已向 Mosquitto 发送 MQTT 测试报文（temperature=43.2，触发 TSL 高温越限告警）');
                      window.setTimeout(() => void loadAll(), 600);
                    } finally {
                      setMqttTesting(false);
                    }
                  }}
                >
                  MQTT 实测发送
                </Button>
                <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateOpen(true)}>新增设备</Button>
              </div>
            }
          />
        </div>
      )}

      {subTab === 'plugins' && (
        <ProTable
          title="厂商协议插件包（上传 .zip 含 manifest.json + driver.py，AST 静态安全校验）"
          columns={pluginColumns}
          data={plugins}
          rowKey={(r) => r.id}
          loading={loading}
          onRefresh={() => void loadAll()}
          toolbarRight={
            <div className="flex items-center gap-2">
              <a
                href="/iot-api/api/v1/iot/plugins/sample-package"
                className="inline-flex h-7 items-center gap-1 rounded border border-[#d9d9d9] bg-white px-2.5 text-xs text-black/75 hover:border-[var(--brand-primary)] hover:text-[var(--brand-primary)]"
              >
                <Download className="h-3.5 w-3.5" /> 下载示例插件包
              </a>
              <input ref={fileRef} type="file" accept=".zip" className="hidden" onChange={(e) => void handleUploadPlugin(e.target.files?.[0])} />
              <Button variant="primary" size="sm" loading={uploadingPlugin} icon={<Upload className="h-3.5 w-3.5" />} onClick={() => fileRef.current?.click()}>
                上传插件包 (.zip)
              </Button>
            </div>
          }
        />
      )}

      {subTab === 'products' && (
        <ProTable
          title="产品与物模型（TSL）定义"
          columns={prodColumns}
          data={products}
          rowKey={(r) => r.id}
          loading={loading}
          onRefresh={() => void loadAll()}
          toolbarRight={<Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={openCreateProduct}>新建产品与物模型</Button>}
        />
      )}

      {subTab === 'telemetry' && (
        <ProTable
          title="遥测与告警流水"
          columns={teleColumns}
          data={telemetry}
          rowKey={(r) => r.id}
          loading={loading}
          onRefresh={() => void loadAll()}
          toolbarRight={
            <label className="inline-flex items-center gap-1.5 text-xs text-black/70">
              <input type="checkbox" checked={alarmOnly} onChange={(e) => setAlarmOnly(e.target.checked)} /> 仅看告警
            </label>
          }
        />
      )}

      <ModalDialog open={schemaModal !== null} onClose={() => setSchemaModal(null)} title={`插件配置 Schema — ${schemaModal?.name || ''}`} maxWidthClass="max-w-lg">
        <pre className="max-h-96 overflow-auto rounded bg-[#0f172a] p-3 font-mono text-[11px] text-emerald-300">
          {JSON.stringify(schemaModal?.config_schema || {}, null, 2)}
        </pre>
      </ModalDialog>

      <ModalDialog open={tslJsonModal !== null} onClose={() => setTslJsonModal(null)} title={`物模型 TSL 定义 — ${tslJsonModal?.name || ''}`} maxWidthClass="max-w-2xl">
        <pre className="max-h-[420px] overflow-auto rounded bg-[#0f172a] p-3 font-mono text-[11px] text-sky-300">
          {JSON.stringify(tslJsonModal?.tsl_schema || {}, null, 2)}
        </pre>
      </ModalDialog>

      <ModalDialog open={createOpen} onClose={() => setCreateOpen(false)} title="注册新 IoT 设备" maxWidthClass="max-w-lg">
        <form onSubmit={handleCreateDevice} className="space-y-3 text-xs">
          <div className="grid grid-cols-2 gap-3">
            <div><label className="tian-required mb-1 block font-medium">设备编码</label><input required className="ant-input h-9 w-full px-2.5 font-mono" value={deviceCode} onChange={(e) => setDeviceCode(e.target.value)} /></div>
            <div><label className="tian-required mb-1 block font-medium">设备名称</label><input required className="ant-input h-9 w-full px-2.5" value={deviceName} onChange={(e) => setDeviceName(e.target.value)} /></div>
          </div>
          <div className="grid grid-cols-3 gap-2">
            <div>
              <label className="mb-1 block font-medium">所属产品</label>
              <select className="ant-input h-9 w-full px-2" value={deviceProductId} onChange={(e) => setDeviceProductId(e.target.value)}>
                <option value="">不绑定</option>
                {products.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select>
            </div>
            <div><label className="mb-1 block font-medium">类型</label><select className="ant-input h-9 w-full px-2" value={category} onChange={(e) => setCategory(e.target.value)}><option value="SENSOR">SENSOR</option><option value="METER">METER</option><option value="GATEWAY">GATEWAY</option></select></div>
            <div><label className="mb-1 block font-medium">协议</label><select className="ant-input h-9 w-full px-2" value={protocol} onChange={(e) => setProtocol(e.target.value)}><option value="MQTT">MQTT</option><option value="HTTP">HTTP</option><option value="MODBUS_TCP">MODBUS_TCP</option></select></div>
          </div>
          <div><label className="mb-1 block font-medium">安装位置</label><input className="ant-input h-9 w-full px-2.5" value={location} onChange={(e) => setLocation(e.target.value)} /></div>
          <div className="flex justify-end gap-2 border-t border-[#f0f0f0] pt-3">
            <Button variant="default" size="md" onClick={() => setCreateOpen(false)}>取消</Button>
            <Button type="submit" variant="primary" size="md" loading={saving}>保存</Button>
          </div>
        </form>
      </ModalDialog>

      <ModalDialog open={prodOpen} onClose={() => setProdOpen(false)} title={editingProdId ? '编辑产品与物模型（TSL）' : '新建产品与物模型（TSL）'} maxWidthClass="max-w-4xl">
        <form
          onSubmit={handleCreateProduct}
          onChange={() => {
            if (tslFormError) setTslFormError('');
          }}
          className="space-y-3 text-xs"
        >
          <div className="grid grid-cols-3 gap-2">
            <div><label className="tian-required mb-1 block font-medium">产品编码</label><input required disabled={Boolean(editingProdId)} className="ant-input h-9 w-full px-2 font-mono" value={prodCode} onChange={(e) => setProdCode(e.target.value)} placeholder="gas-sensor-v1" /></div>
            <div><label className="tian-required mb-1 block font-medium">产品名称</label><input required className="ant-input h-9 w-full px-2" value={prodName} onChange={(e) => setProdName(e.target.value)} placeholder="可燃气体探测器" /></div>
            <div>
              <label className="mb-1 block font-medium">驱动插件</label>
              <select className="ant-input h-9 w-full px-2" value={prodPluginId} onChange={(e) => setProdPluginId(e.target.value)}>
                <option value="">不绑定</option>
                {plugins.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#eef0f4] bg-[#fafbfc] px-3 py-2">
            <span className="text-[11px] text-black/50">支持 enum_specs、struct 子字段、事件/服务参数及 TSL JSON 导入导出</span>
            <div className="flex items-center gap-2">
              <input
                ref={tslFileRef}
                type="file"
                accept=".json,application/json"
                className="hidden"
                onChange={(e) => void handleImportTsl(e.target.files?.[0])}
              />
              <Button variant="default" size="sm" icon={<Upload className="h-3.5 w-3.5" />} onClick={() => tslFileRef.current?.click()}>
                导入 JSON
              </Button>
              <Button variant="default" size="sm" icon={<Download className="h-3.5 w-3.5" />} onClick={handleExportCurrentTsl}>
                导出 JSON
              </Button>
            </div>
          </div>

          {tslFormError && (
            <div role="alert" className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
              {tslFormError}
            </div>
          )}

          <div className="space-y-2 rounded-lg border border-[#eef0f4] p-2.5">
            <TslParamListEditor
              title="属性列表（Properties）"
              items={tslProps}
              onChange={setTslProps}
              addLabel="添加属性"
              showAccess
            />
          </div>
          <div className="space-y-2 rounded-lg border border-[#eef0f4] p-2.5">
            <div className="flex items-center justify-between font-medium">
              <span>事件定义（Events）</span>
              <Button variant="link" size="xs" icon={<Plus className="h-3 w-3" />} onClick={() => setTslEvents((prev) => [...prev, { code: '', name: '', level: 'WARN', output_params: [] }])}>
                添加事件
              </Button>
            </div>
            {tslEvents.length === 0 && <div className="py-1 text-[11px] text-black/35">暂无定义</div>}
            {tslEvents.map((ev, idx) => (
              <div key={idx} className="space-y-2 rounded-md border border-[#dfe4ec] bg-[#fafbfc] p-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <input className="ant-input h-8 w-36 px-2 font-mono" placeholder="事件编码" value={ev.code} onChange={(e) => setTslEvents((p) => p.map((x, i) => (i === idx ? { ...x, code: e.target.value } : x)))} />
                  <input className="ant-input h-8 w-40 px-2" placeholder="事件名称" value={ev.name} onChange={(e) => setTslEvents((p) => p.map((x, i) => (i === idx ? { ...x, name: e.target.value } : x)))} />
                  <select className="ant-input h-8 w-28 px-1.5" value={ev.level} onChange={(e) => setTslEvents((p) => p.map((x, i) => (i === idx ? { ...x, level: e.target.value } : x)))}>
                    <option value="INFO">INFO</option><option value="WARN">WARN</option><option value="ERROR">ERROR</option>
                  </select>
                  <input className="ant-input h-8 min-w-40 flex-1 px-2" placeholder="事件描述（可选）" value={ev.description ?? ''} onChange={(e) => setTslEvents((p) => p.map((x, i) => (i === idx ? { ...x, description: e.target.value } : x)))} />
                  <Button variant="link-danger" size="xs" onClick={() => setTslEvents((p) => p.filter((_, i) => i !== idx))}>删</Button>
                </div>
                <div className="rounded-md bg-white p-2">
                  <TslParamListEditor
                    title="输出参数（output_params）"
                    items={ev.output_params ?? []}
                    onChange={(output_params) => setTslEvents((p) => p.map((x, i) => (
                      i === idx ? { ...x, output_params } : x
                    )))}
                    addLabel="添加输出参数"
                  />
                </div>
              </div>
            ))}
          </div>
          <div className="space-y-2 rounded-lg border border-[#eef0f4] p-2.5">
            <div className="flex items-center justify-between font-medium">
              <span>服务指令（Services）</span>
              <Button variant="link" size="xs" icon={<Plus className="h-3 w-3" />} onClick={() => setTslServices((prev) => [...prev, { code: '', name: '', call_type: 'async', input_params: [], output_params: [] }])}>
                添加服务
              </Button>
            </div>
            {tslServices.length === 0 && <div className="py-1 text-[11px] text-black/35">暂无定义</div>}
            {tslServices.map((sv, idx) => (
              <div key={idx} className="space-y-2 rounded-md border border-[#dfe4ec] bg-[#fafbfc] p-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <input className="ant-input h-8 w-36 px-2 font-mono" placeholder="服务编码" value={sv.code} onChange={(e) => setTslServices((p) => p.map((x, i) => (i === idx ? { ...x, code: e.target.value } : x)))} />
                  <input className="ant-input h-8 w-40 px-2" placeholder="服务名称" value={sv.name} onChange={(e) => setTslServices((p) => p.map((x, i) => (i === idx ? { ...x, name: e.target.value } : x)))} />
                  <select className="ant-input h-8 w-32 px-1.5" value={sv.call_type} onChange={(e) => setTslServices((p) => p.map((x, i) => (i === idx ? { ...x, call_type: e.target.value } : x)))}>
                    <option value="sync">同步 (sync)</option><option value="async">异步 (async)</option>
                  </select>
                  <input className="ant-input h-8 min-w-40 flex-1 px-2" placeholder="服务描述（可选）" value={sv.description ?? ''} onChange={(e) => setTslServices((p) => p.map((x, i) => (i === idx ? { ...x, description: e.target.value } : x)))} />
                  <Button variant="link-danger" size="xs" onClick={() => setTslServices((p) => p.filter((_, i) => i !== idx))}>删</Button>
                </div>
                <div className="grid gap-2 lg:grid-cols-2">
                  <div className="rounded-md bg-white p-2">
                    <TslParamListEditor
                      title="输入参数（input_params）"
                      items={sv.input_params ?? []}
                      onChange={(input_params) => setTslServices((p) => p.map((x, i) => (
                        i === idx ? { ...x, input_params } : x
                      )))}
                      addLabel="添加输入参数"
                    />
                  </div>
                  <div className="rounded-md bg-white p-2">
                    <TslParamListEditor
                      title="输出参数（output_params）"
                      items={sv.output_params ?? []}
                      onChange={(output_params) => setTslServices((p) => p.map((x, i) => (
                        i === idx ? { ...x, output_params } : x
                      )))}
                      addLabel="添加输出参数"
                    />
                  </div>
                </div>
              </div>
            ))}
          </div>
          <div className="flex justify-end gap-2 border-t border-[#f0f0f0] pt-3">
            <Button variant="default" size="md" onClick={() => setProdOpen(false)}>取消</Button>
            <Button type="submit" variant="primary" size="md" loading={saving}>保存</Button>
          </div>
        </form>
      </ModalDialog>

      <ModalDialog open={reportTarget !== null} onClose={() => setReportTarget(null)} title={`模拟遥测上报 — ${reportTarget?.name || ''}`} maxWidthClass="max-w-md">
        <form onSubmit={handleReport} className="space-y-3 text-xs">
          <div className="grid grid-cols-3 gap-2">
            <div><label className="tian-required mb-1 block font-medium">指标名</label><input required className="ant-input h-9 w-full px-2 font-mono" value={metricKey} onChange={(e) => setMetricKey(e.target.value)} /></div>
            <div><label className="tian-required mb-1 block font-medium">数值</label><input required className="ant-input h-9 w-full px-2 font-mono" value={metricValue} onChange={(e) => setMetricValue(e.target.value)} /></div>
            <div><label className="mb-1 block font-medium">单位</label><input className="ant-input h-9 w-full px-2" value={metricUnit} onChange={(e) => setMetricUnit(e.target.value)} /></div>
          </div>
          <label className="inline-flex items-center gap-2"><input type="checkbox" checked={isAlarm} onChange={(e) => setIsAlarm(e.target.checked)} /> 标记为告警事件</label>
          <div className="flex justify-end gap-2 border-t border-[#f0f0f0] pt-3">
            <Button variant="default" size="md" onClick={() => setReportTarget(null)}>取消</Button>
            <Button type="submit" variant="primary" size="md">上报</Button>
          </div>
        </form>
      </ModalDialog>
    </div>
  );
};
