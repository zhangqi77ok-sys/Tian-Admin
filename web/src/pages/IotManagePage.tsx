import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  Box,
  Cpu,
  Download,
  FileArchive,
  Plus,
  Power,
  Puzzle,
  Radio,
  Trash2,
  Upload,
  Wifi,
  Eye,
  Settings2,
  X,
} from 'lucide-react';
import { ModalDialog } from '../components/ModalDialog';
import { TslWorkbench } from '../components/iot/TslParamEditor';
import { Button } from '../components/ui/Button';
import { ProTable, type ProColumn } from '../components/ui/ProTable';
import { SearchCard } from '../components/ui/SearchCard';
import { StatusTag } from '../components/ui/StatusTag';
import { useApp } from '../context/AppContext';
import { useDict } from '../context/DictContext';
import { apiClient } from '../lib/apiClient';
import {
  normalizeTslSchema,
  parseTslSchemaJson,
  serializeTslSchema,
  type TslEvent,
  type TslParam,
  type TslService,
} from '../lib/tsl';

interface PageOut<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

function formatPluginFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

interface IoTDevice {
  id: string;
  product_id: string | null;
  device_code: string;
  name: string;
  category: string;
  protocol: string;
  location: string | null;
  status: string;
  online_status?: string;
  alarm_active?: boolean;
  gateway_code?: string | null;
  is_enabled: boolean;
  last_seen_at: string | null;
}

function deviceOnlineStatus(device: IoTDevice): string {
  return device.online_status || device.status || 'OFFLINE';
}

function deviceOnlineLabel(status: string): string {
  if (status === 'ONLINE') return '在线';
  if (status === 'GATEWAY_OFFLINE') return '网关离线';
  return '离线';
}

interface ShadowItem {
  key: string;
  label: string;
  value: unknown;
  display_value: string;
  unit: string | null;
}

interface IoTDeviceDetail extends IoTDevice {
  product_name: string | null;
  shadow_reported: Record<string, unknown>;
  shadow_items: ShadowItem[];
  events: TslEvent[];
  services: TslService[];
}

interface DeviceEventItem {
  id: string;
  event_code: string;
  event_name: string;
  level: string;
  param_items: Array<{ key: string; label: string; display_value: string; unit: string | null }>;
  recorded_at: string;
}

interface ServiceCallItem {
  id: string;
  service_code: string;
  service_name: string;
  call_type: string;
  status: string;
  created_at: string;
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
  metric_label?: string | null;
  metric_value: string;
  unit: string | null;
  is_alarm: boolean;
  recorded_at: string;
}

interface IoTSummary {
  total_devices: number;
  online_devices: number;
  offline_devices: number;
  alarm_devices?: number;
  alarm_count: number;
  telemetry_count: number;
  plugin_count: number;
  product_count: number;
}

export const IotManagePage: React.FC = () => {
  const { notifySuccess, currentUser, session } = useApp();
  const { getDictOptions } = useDict();
  const protocolOptions = getDictOptions('iot_protocol');
  const protocolChoices = protocolOptions.length > 0
    ? protocolOptions
    : [
        { value: 'MQTT', label: 'MQTT' },
        { value: 'HTTP', label: 'HTTP' },
        { value: 'MODBUS_TCP', label: 'Modbus TCP' },
      ];
  const iotScope =
    currentUser?.is_super_admin || session?.is_super_admin ? { omitTenantHeader: true } : undefined;
  const [subTab, setSubTab] = useState<'devices' | 'plugins' | 'products' | 'telemetry'>('devices');
  const [summary, setSummary] = useState<IoTSummary | null>(null);
  const [devices, setDevices] = useState<IoTDevice[]>([]);
  const [plugins, setPlugins] = useState<IoTPlugin[]>([]);
  const [products, setProducts] = useState<IoTProduct[]>([]);
  const [telemetry, setTelemetry] = useState<IoTTelemetry[]>([]);
  const [deviceTotal, setDeviceTotal] = useState(0);
  const [pluginTotal, setPluginTotal] = useState(0);
  const [productTotal, setProductTotal] = useState(0);
  const [telemetryTotal, setTelemetryTotal] = useState(0);
  const [devicePage, setDevicePage] = useState(1);
  const [pluginPage, setPluginPage] = useState(1);
  const [productPage, setProductPage] = useState(1);
  const [telemetryPage, setTelemetryPage] = useState(1);
  const [devicePageSize, setDevicePageSize] = useState(10);
  const [pluginPageSize, setPluginPageSize] = useState(10);
  const [productPageSize, setProductPageSize] = useState(10);
  const [telemetryPageSize, setTelemetryPageSize] = useState(10);
  const [productOptions, setProductOptions] = useState<IoTProduct[]>([]);
  const [pluginOptions, setPluginOptions] = useState<IoTPlugin[]>([]);
  const [detail, setDetail] = useState<IoTDeviceDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [operateTarget, setOperateTarget] = useState<IoTDeviceDetail | null>(null);
  const [operateTab, setOperateTab] = useState<'services' | 'events'>('services');
  const [operateLoading, setOperateLoading] = useState(false);
  const [selectedService, setSelectedService] = useState('');
  const [serviceParams, setServiceParams] = useState<Record<string, string>>({});
  const [invoking, setInvoking] = useState(false);
  const [deviceEvents, setDeviceEvents] = useState<DeviceEventItem[]>([]);
  const [eventTotal, setEventTotal] = useState(0);
  const [eventPage, setEventPage] = useState(1);
  const [eventPageSize, setEventPageSize] = useState(10);
  const [serviceCalls, setServiceCalls] = useState<ServiceCallItem[]>([]);
  const [callTotal, setCallTotal] = useState(0);
  const [callPage, setCallPage] = useState(1);
  const [callPageSize, setCallPageSize] = useState(10);
  const [loading, setLoading] = useState(false);

  // Filters
  const [kw, setKw] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [protocolFilter, setProtocolFilter] = useState('');
  const [alarmOnly, setAlarmOnly] = useState(false);
  const [teleKw, setTeleKw] = useState('');
  const [teleMetric, setTeleMetric] = useState('');

  // Plugin upload
  const fileRef = useRef<HTMLInputElement | null>(null);
  const [uploadingPlugin, setUploadingPlugin] = useState(false);
  const [pluginCreateOpen, setPluginCreateOpen] = useState(false);
  const [pluginName, setPluginName] = useState('');
  const [pluginVersion, setPluginVersion] = useState('1.0.0');
  const [pluginProtocol, setPluginProtocol] = useState('MQTT');
  const [pluginCode, setPluginCode] = useState('');
  const [pluginDesc, setPluginDesc] = useState('');
  const [pluginFile, setPluginFile] = useState<File | null>(null);
  const [pluginFileError, setPluginFileError] = useState('');
  const [pluginDragOver, setPluginDragOver] = useState(false);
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
      const deviceQs = new URLSearchParams({
        page: String(devicePage),
        page_size: String(devicePageSize),
      });
      if (kw.trim()) deviceQs.set('keyword', kw.trim());
      if (statusFilter) deviceQs.set('status', statusFilter);
      if (protocolFilter) deviceQs.set('protocol', protocolFilter);
      const telemetryQs = new URLSearchParams({
        page: String(telemetryPage),
        page_size: String(telemetryPageSize),
      });
      if (alarmOnly) telemetryQs.set('alarm_only', 'true');
      if (teleKw.trim()) telemetryQs.set('keyword', teleKw.trim());
      if (teleMetric.trim()) telemetryQs.set('metric_key', teleMetric.trim());
      const [sRes, dRes, pRes, prodRes, tRes, prodOpt, pluginOpt] = await Promise.all([
        apiClient.get<IoTSummary>('/iot-api/api/v1/iot/summary', iotScope),
        apiClient.get<PageOut<IoTDevice>>(`/iot-api/api/v1/iot/devices?${deviceQs.toString()}`, iotScope),
        apiClient.get<PageOut<IoTPlugin>>(
          `/iot-api/api/v1/iot/plugins?page=${pluginPage}&page_size=${pluginPageSize}`,
          iotScope,
        ),
        apiClient.get<PageOut<IoTProduct>>(
          `/iot-api/api/v1/iot/products?page=${productPage}&page_size=${productPageSize}`,
          iotScope,
        ),
        apiClient.get<PageOut<IoTTelemetry>>(`/iot-api/api/v1/iot/telemetry?${telemetryQs.toString()}`, iotScope),
        apiClient.get<PageOut<IoTProduct>>('/iot-api/api/v1/iot/products?page=1&page_size=100', iotScope),
        apiClient.get<PageOut<IoTPlugin>>('/iot-api/api/v1/iot/plugins?page=1&page_size=100', iotScope),
      ]);
      setSummary(sRes.data);
      setDevices(dRes.data.items);
      setDeviceTotal(dRes.data.total);
      setPlugins(pRes.data.items);
      setPluginTotal(pRes.data.total);
      setProducts(prodRes.data.items);
      setProductTotal(prodRes.data.total);
      setTelemetry(tRes.data.items);
      setTelemetryTotal(tRes.data.total);
      setProductOptions(prodOpt.data.items);
      setPluginOptions(pluginOpt.data.items);
    } finally {
      setLoading(false);
    }
  }, [
    kw,
    statusFilter,
    protocolFilter,
    alarmOnly,
    teleKw,
    teleMetric,
    devicePage,
    pluginPage,
    productPage,
    telemetryPage,
    devicePageSize,
    pluginPageSize,
    productPageSize,
    telemetryPageSize,
    currentUser?.is_super_admin,
    session?.is_super_admin,
  ]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const openDetail = async (device: IoTDevice) => {
    setDetailLoading(true);
    try {
      const res = await apiClient.get<IoTDeviceDetail>(`/iot-api/api/v1/iot/devices/${device.id}`, iotScope);
      setDetail(res.data);
    } finally {
      setDetailLoading(false);
    }
  };

  const loadOperateData = useCallback(async (deviceId: string) => {
    const [eventRes, callRes] = await Promise.all([
      apiClient.get<PageOut<DeviceEventItem>>(
        `/iot-api/api/v1/iot/devices/${deviceId}/events?page=${eventPage}&page_size=${eventPageSize}`,
        iotScope,
      ),
      apiClient.get<PageOut<ServiceCallItem>>(
        `/iot-api/api/v1/iot/devices/${deviceId}/service-calls?page=${callPage}&page_size=${callPageSize}`,
        iotScope,
      ),
    ]);
    setDeviceEvents(eventRes.data.items);
    setEventTotal(eventRes.data.total);
    setServiceCalls(callRes.data.items);
    setCallTotal(callRes.data.total);
  }, [eventPage, eventPageSize, callPage, callPageSize, currentUser?.is_super_admin, session?.is_super_admin]);

  const openOperate = async (device: IoTDevice) => {
    setOperateLoading(true);
    setOperateTab('services');
    setEventPage(1);
    setCallPage(1);
    try {
      const res = await apiClient.get<IoTDeviceDetail>(`/iot-api/api/v1/iot/devices/${device.id}`, iotScope);
      setOperateTarget(res.data);
      const firstService = res.data.services[0];
      setSelectedService(firstService?.code ?? '');
      setServiceParams({});
    } finally {
      setOperateLoading(false);
    }
  };

  useEffect(() => {
    if (!operateTarget) return;
    void loadOperateData(operateTarget.id);
  }, [operateTarget, loadOperateData]);

  const currentService = operateTarget?.services.find((item) => item.code === selectedService) ?? null;

  const handleInvokeService = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!operateTarget || !currentService) return;
    setInvoking(true);
    try {
      const params: Record<string, unknown> = {};
      for (const param of currentService.input_params ?? []) {
        const raw = serviceParams[param.code];
        if (raw === undefined || raw === '') continue;
        params[param.code] = param.data_type === 'int' || param.data_type === 'float' ? Number(raw) : raw;
      }
      await apiClient.post(`/iot-api/api/v1/iot/devices/${operateTarget.id}/services/invoke`, {
        service_code: currentService.code,
        params,
      }, iotScope);
      notifySuccess(`已下发服务「${currentService.name}」`);
      await loadOperateData(operateTarget.id);
    } finally {
      setInvoking(false);
    }
  };

  const openPluginCreate = () => {
    setPluginName('');
    setPluginVersion('1.0.0');
    setPluginProtocol(protocolChoices[0]?.value || 'MQTT');
    setPluginCode('');
    setPluginDesc('');
    setPluginFile(null);
    setPluginFileError('');
    setPluginDragOver(false);
    if (fileRef.current) fileRef.current.value = '';
    setPluginCreateOpen(true);
  };

  const applyPluginFile = (file: File | null) => {
    if (!file) {
      setPluginFile(null);
      setPluginFileError('');
      if (fileRef.current) fileRef.current.value = '';
      return;
    }
    if (!file.name.toLowerCase().endsWith('.zip')) {
      setPluginFile(null);
      setPluginFileError('请上传 .zip 插件包');
      if (fileRef.current) fileRef.current.value = '';
      return;
    }
    setPluginFile(file);
    setPluginFileError('');
  };

  const handleCreatePlugin = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!pluginFile) {
      setPluginFileError('请先上传插件包');
      return;
    }
    setUploadingPlugin(true);
    try {
      const fd = new FormData();
      fd.append('file', pluginFile);
      fd.append('name', pluginName.trim());
      fd.append('version', pluginVersion.trim());
      fd.append('protocol', pluginProtocol);
      if (pluginCode.trim()) fd.append('plugin_code', pluginCode.trim());
      if (pluginDesc.trim()) fd.append('description', pluginDesc.trim());
      const res = await apiClient.post<IoTPlugin>('/iot-api/api/v1/iot/plugins/upload', fd, {
        operationName: 'POST /iot/plugins/upload',
      });
      setPluginCreateOpen(false);
      notifySuccess(`插件「${res.data.name} v${res.data.version}」已新增并启用`);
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
      notifySuccess('已注册新 IoT 设备');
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
    { key: 'location', title: '安装位置', render: (r) => <span className="text-xs text-black/70">{r.location || '-'}</span> },
    {
      key: 'status',
      title: '状态',
      render: (r) => {
        const online = deviceOnlineStatus(r);
        return (
          <div className="flex flex-wrap items-center gap-1">
            <StatusTag tone={online === 'ONLINE' ? 'green' : online === 'GATEWAY_OFFLINE' ? 'orange' : 'default'}>
              {deviceOnlineLabel(online)}
            </StatusTag>
            {r.alarm_active ? <StatusTag tone="red">告警</StatusTag> : null}
          </div>
        );
      },
    },
    {
      key: 'actions',
      title: '操作',
      render: (r) => (
        <div className="flex items-center gap-2.5">
          <Button variant="link" size="xs" icon={<Eye className="h-3 w-3" />} onClick={() => void openDetail(r)}>
            详情
          </Button>
          <Button variant="link" size="xs" icon={<Settings2 className="h-3 w-3" />} onClick={() => void openOperate(r)}>
            操作
          </Button>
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
    {
      key: 'metric',
      title: '指标',
      render: (r) => (
        <div>
          <div className="text-xs font-medium text-black/85">{r.metric_label || r.metric_key}</div>
          {r.metric_label && r.metric_label !== r.metric_key && (
            <div className="font-mono text-[10px] text-black/45">{r.metric_key}</div>
          )}
        </div>
      ),
    },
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
          <Button variant={subTab === 'devices' ? 'primary' : 'ghost'} size="md" onClick={() => setSubTab('devices')}>设备台账 ({deviceTotal})</Button>
          <Button variant={subTab === 'plugins' ? 'primary' : 'ghost'} size="md" onClick={() => setSubTab('plugins')}>协议插件 ({pluginTotal})</Button>
          <Button variant={subTab === 'products' ? 'primary' : 'ghost'} size="md" onClick={() => setSubTab('products')}>产品与物模型 ({productTotal})</Button>
          <Button variant={subTab === 'telemetry' ? 'primary' : 'ghost'} size="md" onClick={() => setSubTab('telemetry')}>遥测与告警 ({telemetryTotal})</Button>
        </div>
      </div>

      {subTab === 'devices' && (
        <div className="space-y-3">
          <SearchCard onReset={() => { setKw(''); setStatusFilter(''); setProtocolFilter(''); setDevicePage(1); }}>
            <input className="ant-input h-8 w-52 px-2.5 text-xs" value={kw} onChange={(e) => { setKw(e.target.value); setDevicePage(1); }} placeholder="搜索设备名称 / 编码 / 位置" />
            <select className="ant-input h-8 w-28 px-2 text-xs" value={statusFilter} onChange={(e) => { setStatusFilter(e.target.value); setDevicePage(1); }}>
              <option value="">全部状态</option><option value="ONLINE">在线</option><option value="OFFLINE">离线</option><option value="GATEWAY_OFFLINE">网关离线</option><option value="ALARM">告警</option>
            </select>
            <select className="ant-input h-8 w-32 px-2 text-xs" value={protocolFilter} onChange={(e) => { setProtocolFilter(e.target.value); setDevicePage(1); }}>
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
            serverPagination={{
              page: devicePage,
              pageSize: devicePageSize,
              total: deviceTotal,
              onPageChange: setDevicePage,
              onPageSizeChange: (size) => {
                setDevicePageSize(size);
                setDevicePage(1);
              },
            }}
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
          serverPagination={{
            page: pluginPage,
            pageSize: pluginPageSize,
            total: pluginTotal,
            onPageChange: setPluginPage,
            onPageSizeChange: (size) => {
              setPluginPageSize(size);
              setPluginPage(1);
            },
          }}
          toolbarRight={
            <div className="flex items-center gap-2">
              <a
                href="/iot-api/api/v1/iot/plugins/sample-package"
                className="inline-flex h-7 items-center gap-1 rounded border border-[#d9d9d9] bg-white px-2.5 text-xs text-black/75 hover:border-[var(--brand-primary)] hover:text-[var(--brand-primary)]"
              >
                <Download className="h-3.5 w-3.5" /> 下载示例插件包
              </a>
              <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={openPluginCreate}>
                新增插件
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
          serverPagination={{
            page: productPage,
            pageSize: productPageSize,
            total: productTotal,
            onPageChange: setProductPage,
            onPageSizeChange: (size) => {
              setProductPageSize(size);
              setProductPage(1);
            },
          }}
          toolbarRight={<Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={openCreateProduct}>新建产品与物模型</Button>}
        />
      )}

      {subTab === 'telemetry' && (
        <div className="space-y-3">
          <SearchCard
            onReset={() => {
              setTeleKw('');
              setTeleMetric('');
              setAlarmOnly(false);
              setTelemetryPage(1);
            }}
          >
            <input
              className="ant-input h-8 w-52 px-2.5 text-xs"
              value={teleKw}
              onChange={(e) => {
                setTeleKw(e.target.value);
                setTelemetryPage(1);
              }}
              placeholder="搜索设备名称 / 编码 / 指标"
            />
            <input
              className="ant-input h-8 w-36 px-2.5 font-mono text-xs"
              value={teleMetric}
              onChange={(e) => {
                setTeleMetric(e.target.value);
                setTelemetryPage(1);
              }}
              placeholder="指标编码（如 temperature）"
            />
            <label className="inline-flex items-center gap-1.5 text-xs text-black/70">
              <input
                type="checkbox"
                checked={alarmOnly}
                onChange={(e) => {
                  setAlarmOnly(e.target.checked);
                  setTelemetryPage(1);
                }}
              /> 仅看告警
            </label>
          </SearchCard>
          <ProTable
            title="遥测与告警流水"
            columns={teleColumns}
            data={telemetry}
            rowKey={(r) => r.id}
            loading={loading}
            onRefresh={() => void loadAll()}
            serverPagination={{
              page: telemetryPage,
              pageSize: telemetryPageSize,
              total: telemetryTotal,
              onPageChange: setTelemetryPage,
              onPageSizeChange: (size) => {
                setTelemetryPageSize(size);
                setTelemetryPage(1);
              },
            }}
          />
        </div>
      )}

      <ModalDialog
        open={detail !== null || detailLoading}
        onClose={() => setDetail(null)}
        title={`设备详情 — ${detail?.name || ''}`}
        maxWidthClass="max-w-2xl"
      >
        {detailLoading && !detail ? (
          <div className="py-8 text-center text-xs text-black/45">详情加载中…</div>
        ) : detail ? (
          <div className="space-y-3 text-xs">
            <div className="grid grid-cols-2 gap-2">
              <div><span className="text-black/45">设备编码</span><div className="font-mono">{detail.device_code}</div></div>
              <div><span className="text-black/45">所属产品</span><div>{detail.product_name || '未绑定'}</div></div>
              <div><span className="text-black/45">协议</span><div>{detail.protocol}</div></div>
              <div><span className="text-black/45">安装位置</span><div>{detail.location || '-'}</div></div>
              <div>
                <span className="text-black/45">状态</span>
                <div>
                  {deviceOnlineLabel(deviceOnlineStatus(detail))}
                  {detail.alarm_active ? ' · 告警' : ''}
                </div>
              </div>
              <div>
                <span className="text-black/45">最近上报</span>
                <div className="font-mono">{detail.last_seen_at ? detail.last_seen_at.slice(0, 19).replace('T', ' ') : '-'}</div>
              </div>
            </div>
            <div>
              <div className="mb-1.5 font-medium text-black/80">最新影子快照</div>
              {detail.shadow_items.length === 0 ? (
                <div className="rounded border border-[#f0f0f0] px-3 py-4 text-center text-black/45">暂无影子数据</div>
              ) : (
                <table className="ehs-table w-full text-left text-[12px]">
                  <thead className="bg-[#fafafa] text-black/70">
                    <tr>
                      <th className="px-3 py-2">属性</th>
                      <th className="px-3 py-2">当前值</th>
                    </tr>
                  </thead>
                  <tbody>
                    {detail.shadow_items.map((item) => (
                      <tr key={item.key} className="border-t border-[#f0f0f0]">
                        <td className="px-3 py-2">
                          <div>{item.label}</div>
                          <div className="font-mono text-[10px] text-black/40">{item.key}</div>
                        </td>
                        <td className="px-3 py-2 font-mono">
                          {item.display_value}
                          {item.unit ? ` ${item.unit}` : ''}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>
        ) : null}
      </ModalDialog>

      <ModalDialog
        open={operateTarget !== null || operateLoading}
        onClose={() => setOperateTarget(null)}
        title={`设备操作 — ${operateTarget?.name || ''}`}
        maxWidthClass="max-w-3xl"
      >
        {operateLoading && !operateTarget ? (
          <div className="py-8 text-center text-xs text-black/45">操作面板加载中…</div>
        ) : operateTarget ? (
          <div className="space-y-3 text-xs">
            <div className="flex gap-1.5">
              <Button variant={operateTab === 'services' ? 'primary' : 'ghost'} size="sm" onClick={() => setOperateTab('services')}>
                服务调用
              </Button>
              <Button variant={operateTab === 'events' ? 'primary' : 'ghost'} size="sm" onClick={() => setOperateTab('events')}>
                事件记录
              </Button>
            </div>
            {operateTab === 'services' ? (
              <div className="space-y-3">
                {operateTarget.services.length === 0 ? (
                  <div className="rounded border border-[#f0f0f0] px-3 py-4 text-center text-black/45">该产品未定义可调用服务</div>
                ) : (
                  <form onSubmit={handleInvokeService} className="space-y-3">
                    <div>
                      <label className="mb-1 block font-medium">选择服务</label>
                      <select
                        className="ant-input h-9 w-full px-2"
                        value={selectedService}
                        onChange={(e) => {
                          setSelectedService(e.target.value);
                          setServiceParams({});
                        }}
                      >
                        {operateTarget.services.map((item) => (
                          <option key={item.code} value={item.code}>
                            {item.name}（{item.call_type === 'sync' ? '同步' : '异步'}）
                          </option>
                        ))}
                      </select>
                    </div>
                    {(currentService?.input_params ?? []).map((param) => (
                      <div key={param.code}>
                        <label className={`mb-1 block font-medium ${param.required ? 'tian-required' : ''}`}>
                          {param.name}
                          {param.unit ? ` (${param.unit})` : ''}
                        </label>
                        <input
                          required={Boolean(param.required)}
                          className="ant-input h-9 w-full px-2.5"
                          value={serviceParams[param.code] ?? ''}
                          onChange={(e) => setServiceParams((prev) => ({ ...prev, [param.code]: e.target.value }))}
                        />
                      </div>
                    ))}
                    <div className="flex justify-end">
                      <Button type="submit" variant="primary" size="md" loading={invoking}>下发服务</Button>
                    </div>
                  </form>
                )}
                <ProTable
                  title="服务调用记录"
                  columns={[
                    { key: 'name', title: '服务', render: (r) => r.service_name },
                    { key: 'type', title: '调用方式', render: (r) => (r.call_type === 'sync' ? '同步' : '异步') },
                    { key: 'status', title: '状态', render: (r) => (r.status === 'SENT' ? '已下发' : '已受理') },
                    { key: 'time', title: '时间', render: (r) => r.created_at.slice(0, 19).replace('T', ' ') },
                  ]}
                  data={serviceCalls}
                  rowKey={(r) => r.id}
                  serverPagination={{
                    page: callPage,
                    pageSize: callPageSize,
                    total: callTotal,
                    onPageChange: setCallPage,
                    onPageSizeChange: (size) => {
                      setCallPageSize(size);
                      setCallPage(1);
                    },
                  }}
                />
              </div>
            ) : (
              <div className="space-y-3">
                {operateTarget.events.length > 0 && (
                  <div className="flex flex-wrap gap-1.5">
                    {operateTarget.events.map((item) => (
                      <StatusTag key={item.code} tone={item.level === 'ERROR' ? 'red' : item.level === 'WARN' ? 'orange' : 'blue'}>
                        {item.name}
                      </StatusTag>
                    ))}
                  </div>
                )}
                <ProTable
                  title="设备事件记录"
                  columns={[
                    { key: 'name', title: '事件', render: (r) => r.event_name },
                    { key: 'level', title: '级别', render: (r) => r.level },
                    {
                      key: 'params',
                      title: '参数',
                      render: (r) => r.param_items.map((item) => `${item.label} ${item.display_value}${item.unit ? ` ${item.unit}` : ''}`).join('、') || '-',
                    },
                    { key: 'time', title: '时间', render: (r) => r.recorded_at.slice(0, 19).replace('T', ' ') },
                  ]}
                  data={deviceEvents}
                  rowKey={(r) => r.id}
                  serverPagination={{
                    page: eventPage,
                    pageSize: eventPageSize,
                    total: eventTotal,
                    onPageChange: setEventPage,
                    onPageSizeChange: (size) => {
                      setEventPageSize(size);
                      setEventPage(1);
                    },
                  }}
                />
              </div>
            )}
          </div>
        ) : null}
      </ModalDialog>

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

      <ModalDialog open={pluginCreateOpen} onClose={() => setPluginCreateOpen(false)} title="新增协议插件" maxWidthClass="max-w-lg">
        <form onSubmit={handleCreatePlugin} className="space-y-3 text-xs">
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="tian-required mb-1 block font-medium">名称</label>
              <input required className="ant-input h-9 w-full px-2.5" value={pluginName} onChange={(e) => setPluginName(e.target.value)} />
            </div>
            <div>
              <label className="tian-required mb-1 block font-medium">版本</label>
              <input required className="ant-input h-9 w-full px-2.5 font-mono" value={pluginVersion} onChange={(e) => setPluginVersion(e.target.value)} />
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="tian-required mb-1 block font-medium">协议类型</label>
              <select className="ant-input h-9 w-full px-2" value={pluginProtocol} onChange={(e) => setPluginProtocol(e.target.value)}>
                {protocolChoices.map((item) => (
                  <option key={item.value} value={item.value}>{item.label}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="mb-1 block font-medium">插件编码</label>
              <input className="ant-input h-9 w-full px-2.5 font-mono" value={pluginCode} onChange={(e) => setPluginCode(e.target.value)} placeholder="不填则使用插件包内编码" />
            </div>
          </div>
          <div>
            <label className="mb-1 block font-medium">说明</label>
            <input className="ant-input h-9 w-full px-2.5" value={pluginDesc} onChange={(e) => setPluginDesc(e.target.value)} />
          </div>
          <div>
            <label className="tian-required mb-1 block font-medium">插件包</label>
            <input
              ref={fileRef}
              type="file"
              accept=".zip,application/zip"
              className="hidden"
              onChange={(e) => applyPluginFile(e.target.files?.[0] ?? null)}
            />
            {pluginFile ? (
              <div className="flex items-center justify-between gap-3 rounded-lg border border-[#91caff] bg-[#e6f4ff] px-3 py-2.5">
                <div className="flex min-w-0 items-center gap-2.5">
                  <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md bg-white text-[var(--brand-primary)] shadow-sm">
                    <FileArchive className="h-4 w-4" />
                  </div>
                  <div className="min-w-0">
                    <div className="truncate text-[12.5px] font-medium text-black/85">{pluginFile.name}</div>
                    <div className="mt-0.5 text-[11px] text-black/45">
                      {formatPluginFileSize(pluginFile.size)} · 已选择，保存后启用
                    </div>
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-1">
                  <button
                    type="button"
                    className="rounded px-2 py-1 text-[12px] text-[var(--brand-primary)] hover:bg-white"
                    onClick={() => fileRef.current?.click()}
                  >
                    更换
                  </button>
                  <button
                    type="button"
                    className="inline-flex h-7 w-7 items-center justify-center rounded text-black/45 hover:bg-white hover:text-red-600"
                    title="移除插件包"
                    onClick={() => applyPluginFile(null)}
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            ) : (
              <button
                type="button"
                onClick={() => fileRef.current?.click()}
                onDragEnter={(e) => {
                  e.preventDefault();
                  setPluginDragOver(true);
                }}
                onDragOver={(e) => {
                  e.preventDefault();
                  setPluginDragOver(true);
                }}
                onDragLeave={(e) => {
                  e.preventDefault();
                  setPluginDragOver(false);
                }}
                onDrop={(e) => {
                  e.preventDefault();
                  setPluginDragOver(false);
                  applyPluginFile(e.dataTransfer.files?.[0] ?? null);
                }}
                className={`flex w-full flex-col items-center justify-center rounded-lg border border-dashed px-4 py-5 text-center transition ${
                  pluginDragOver
                    ? 'border-[var(--brand-primary)] bg-[#e6f4ff]'
                    : pluginFileError
                      ? 'border-[#ff4d4f] bg-[#fff2f0]'
                      : 'border-[#91caff] bg-[#f0f7ff] hover:border-[var(--brand-primary)] hover:bg-[#e6f4ff]'
                }`}
              >
                <div className="mb-2 flex h-10 w-10 items-center justify-center rounded-full bg-white text-[var(--brand-primary)] shadow-sm">
                  <Upload className="h-5 w-5" />
                </div>
                <div className="text-[13px] font-medium text-black/85">点击选择，或拖拽插件包到此处</div>
                <div className="mt-1 text-[11.5px] text-black/50">仅支持 .zip，包内需包含 manifest.json 与 driver.py</div>
                <span className="mt-3 inline-flex h-7 items-center rounded border border-[var(--brand-primary)] bg-white px-3 text-[12px] text-[var(--brand-primary)]">
                  选择插件包
                </span>
              </button>
            )}
            <div className="mt-1.5 flex items-center justify-between gap-2">
              {pluginFileError ? (
                <div className="text-[11.5px] text-[#cf1322]">{pluginFileError}</div>
              ) : (
                <span />
              )}
              <a
                href="/iot-api/api/v1/iot/plugins/sample-package"
                className="inline-flex items-center gap-1 text-[11.5px] text-[var(--brand-primary)] hover:underline"
              >
                <Download className="h-3 w-3" /> 下载示例插件包
              </a>
            </div>
          </div>
          <div className="flex justify-end gap-2 border-t border-[#f0f0f0] pt-3">
            <Button variant="default" size="md" onClick={() => setPluginCreateOpen(false)}>取消</Button>
            <Button type="submit" variant="primary" size="md" loading={uploadingPlugin}>保存</Button>
          </div>
        </form>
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
                {productOptions.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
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

      <ModalDialog open={prodOpen} onClose={() => setProdOpen(false)} title={editingProdId ? '编辑产品与物模型（TSL）' : '新建产品与物模型（TSL）'} maxWidthClass="w-[min(94vw,1120px)] max-w-none">
        <form
          onSubmit={handleCreateProduct}
          onChange={() => {
            if (tslFormError) setTslFormError('');
          }}
        >
          <input
            ref={tslFileRef}
            type="file"
            accept=".json,application/json"
            className="hidden"
            onChange={(e) => void handleImportTsl(e.target.files?.[0])}
          />
          <TslWorkbench
            editing={Boolean(editingProdId)}
            product={{ code: prodCode, name: prodName, pluginId: prodPluginId }}
            plugins={pluginOptions}
            properties={tslProps}
            events={tslEvents}
            services={tslServices}
            error={tslFormError}
            saving={saving}
            onProductChange={(patch) => {
              if (patch.code !== undefined) setProdCode(patch.code);
              if (patch.name !== undefined) setProdName(patch.name);
              if (patch.pluginId !== undefined) setProdPluginId(patch.pluginId);
            }}
            onPropertiesChange={setTslProps}
            onEventsChange={setTslEvents}
            onServicesChange={setTslServices}
            onImport={() => tslFileRef.current?.click()}
            onExport={handleExportCurrentTsl}
            onCancel={() => setProdOpen(false)}
          />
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
