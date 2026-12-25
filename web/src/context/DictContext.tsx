import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import type { TagTone } from '../components/ui/StatusTag';
import { apiClient } from '../lib/apiClient';
import type { DictMap } from '../types/api';
import { useApp } from './AppContext';

/**
 * Clean Chinese fallback translations used if backend dict map is still loading
 * or if an optional code is absent from seed dicts.
 */
const FALLBACK_DICT: Record<string, Record<string, { label: string; tone: TagTone }>> = {
  tenant_type: {
    GROUP: { label: '集团总部', tone: 'purple' },
    SUBSIDIARY: { label: '子公司', tone: 'blue' },
    PLANT: { label: '生产厂区', tone: 'green' },
    PLATFORM: { label: '平台管理中心', tone: 'cyan' },
  },
  isolation_mode: {
    SHARED_ROW: { label: '共享行级隔离', tone: 'default' },
    DEDICATED_SCHEMA: { label: '独立 Schema 隔离', tone: 'blue' },
    DEDICATED_DB: { label: '独立数据库隔离', tone: 'purple' },
  },
  user_type: {
    INTERNAL: { label: '内部员工', tone: 'blue' },
    CONTRACTOR: { label: '外部承包商', tone: 'purple' },
    SERVICE: { label: '系统服务账号', tone: 'cyan' },
  },
  status: {
    ACTIVE: { label: '正常', tone: 'green' },
    DISABLED: { label: '已停用', tone: 'red' },
    OFFBOARDED: { label: '已离职', tone: 'red' },
    REVOKED: { label: '已撤销', tone: 'default' },
    EXPIRED: { label: '已过期', tone: 'gold' },
  },
  data_scope: {
    SELF: { label: '仅本人', tone: 'default' },
    SELF_AND_PARTICIPANT: { label: '本人及参与', tone: 'default' },
    DEPT: { label: '本部门', tone: 'cyan' },
    DEPT_SUBTREE: { label: '本部门及下级', tone: 'blue' },
    SITE_GRID: { label: '属地安全网格', tone: 'gold' },
    TENANT: { label: '本单位', tone: 'green' },
    TENANT_SUBTREE: { label: '本单位及下属', tone: 'purple' },
    CUSTOM: { label: '自定义范围', tone: 'orange' },
  },
  field_visibility: {
    READ_WRITE: { label: '可读写', tone: 'green' },
    READ_ONLY: { label: '只读', tone: 'blue' },
    MASKED: { label: '脱敏', tone: 'gold' },
    HIDDEN: { label: '隐藏', tone: 'red' },
  },
  hazard_status: {
    DRAFT: { label: '草稿', tone: 'default' },
    OPEN: { label: '待整改', tone: 'gold' },
    RECTIFIED: { label: '待验收', tone: 'blue' },
    PENDING_HITL: { label: '待人工审批', tone: 'purple' },
    CLOSED: { label: '已闭环', tone: 'green' },
  },
  risk_level: {
    '1': { label: '低风险 L1', tone: 'blue' },
    '2': { label: '一般风险 L2', tone: 'gold' },
    '3': { label: '较大风险 L3', tone: 'orange' },
    '4': { label: '重大风险 L4', tone: 'red' },
    LOW: { label: '低风险 4级', tone: 'blue' },
    MEDIUM: { label: '一般风险 3级', tone: 'gold' },
    GENERAL: { label: '一般风险 3级', tone: 'gold' },
    HIGH: { label: '较大风险 2级', tone: 'orange' },
    CRITICAL: { label: '重大风险 1级', tone: 'red' },
    MAJOR: { label: '重大风险 1级', tone: 'red' },
  },
  iot_protocol: {
    MQTT: { label: 'MQTT', tone: 'blue' },
    HTTP: { label: 'HTTP', tone: 'cyan' },
    MODBUS_TCP: { label: 'Modbus TCP', tone: 'purple' },
  },
  sod_rule_type: {
    STATIC_ROLE: { label: '静态角色互斥', tone: 'blue' },
    DYNAMIC_ACTION: { label: '动态操作互斥', tone: 'purple' },
  },
  enforcement_mode: {
    BLOCK: { label: '强制拦截', tone: 'red' },
    WARN: { label: '预警记录', tone: 'gold' },
  },
  hitl_status: {
    PENDING_APPROVAL: { label: '待人工审批', tone: 'purple' },
    PENDING: { label: '待确认', tone: 'orange' },
    APPROVED: { label: '已批准', tone: 'green' },
    EXECUTED: { label: '已执行', tone: 'green' },
    REJECTED: { label: '已驳回', tone: 'red' },
  },
  config_scope: {
    GLOBAL: { label: '平台全局', tone: 'blue' },
    SERVICE: { label: '微服务级', tone: 'cyan' },
    TENANT: { label: '租户覆盖', tone: 'purple' },
  },
  storage_isolation_mode: {
    SHARED_TABLE_RLS: { label: '共享表 RLS', tone: 'blue' },
    SHARED_DB_TABLE_SHARD: { label: '共享库分表', tone: 'cyan' },
    DEDICATED_DB: { label: '独立物理库', tone: 'orange' },
  },
  storage_migration_state: {
    ACTIVE: { label: '运行中', tone: 'green' },
    DUAL_WRITE: { label: '双写迁移', tone: 'orange' },
    VERIFY: { label: '数据对账', tone: 'blue' },
    CUTOVER: { label: '切流完成', tone: 'green' },
  },
  plugin_status: {
    ENABLED: { label: '已启用', tone: 'green' },
    DISABLED: { label: '已停用', tone: 'default' },
    INSTALLED: { label: '已安装', tone: 'blue' },
    ERROR: { label: '异常', tone: 'red' },
  },
  scheduler_run_status: {
    SUCCEEDED: { label: '执行成功', tone: 'green' },
    SKIPPED_LOCKED: { label: '租约跳过', tone: 'gold' },
    RUNNING: { label: '执行中', tone: 'blue' },
    FAILED: { label: '执行失败', tone: 'red' },
  },
  ai_hitl_status: {
    PENDING: { label: '待确认', tone: 'orange' },
    APPROVED: { label: '已批准', tone: 'green' },
    REJECTED: { label: '已驳回', tone: 'red' },
  },
  open_app_status: {
    ACTIVE: { label: '已启用', tone: 'green' },
    DISABLED: { label: '已停用', tone: 'default' },
    REVOKED: { label: '已吊销', tone: 'red' },
  },
  open_api_scope: {
    'open:forms:read': { label: '读取动态表单', tone: 'blue' },
    'open:forms:write': { label: '提交动态表单', tone: 'cyan' },
    'open:workflows:start': { label: '发起审批流程', tone: 'purple' },
    'open:iot:ingest': { label: '上报设备遥测', tone: 'green' },
    'open:ai:invoke': { label: '调用 AI 能力', tone: 'orange' },
  },
};

function normalizeTone(color?: string | null, fallback: TagTone = 'default'): TagTone {
  switch ((color || '').toLowerCase()) {
    case 'blue':
    case 'primary':
      return 'blue';
    case 'green':
    case 'success':
      return 'green';
    case 'gold':
    case 'yellow':
    case 'warning':
      return 'gold';
    case 'orange':
      return 'orange';
    case 'red':
    case 'danger':
    case 'error':
      return 'red';
    case 'purple':
      return 'purple';
    case 'cyan':
      return 'cyan';
    default:
      return fallback;
  }
}

export interface DictOption {
  value: string;
  label: string;
  tone: TagTone;
}

interface DictContextValue {
  dictMap: DictMap;
  loading: boolean;
  refreshDicts: () => Promise<void>;
  tDict: (
    typeCode: string,
    value?: string | number | null,
    backendLabel?: string | null
  ) => { label: string; tone: TagTone };
  getDictOptions: (typeCode: string) => DictOption[];
}

const DictContext = createContext<DictContextValue | null>(null);

export const DictProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { session } = useApp();
  const [dictMap, setDictMap] = useState<DictMap>({});
  const [loading, setLoading] = useState(false);

  const refreshDicts = useCallback(async () => {
    setLoading(true);
    try {
      const res = await apiClient.get<DictMap>('/iam-api/api/v1/dicts/map', {
        silentError: true,
        operationName: 'GET /api/v1/dicts/map',
        dedupe: false,
      });
      if (res.data && typeof res.data === 'object') {
        setDictMap(res.data);
      }
    } catch {
      // fallback map handles display gracefully
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (session) {
      void refreshDicts();
    }
  }, [session, refreshDicts]);

  const tDict = useCallback(
    (
      typeCode: string,
      value?: string | number | null,
      backendLabel?: string | null
    ): { label: string; tone: TagTone } => {
      if (value === undefined || value === null || value === '') {
        return { label: '-', tone: 'default' };
      }
      const key = String(value);
      const fromServer = dictMap[typeCode]?.[key];
      const fromFallback = FALLBACK_DICT[typeCode]?.[key];

      const label =
        (backendLabel && backendLabel.trim()) ||
        fromServer?.label ||
        fromFallback?.label ||
        key;
      const tone = normalizeTone(fromServer?.tag_color, fromFallback?.tone || 'default');
      return { label, tone };
    },
    [dictMap]
  );

  const getDictOptions = useCallback(
    (typeCode: string): DictOption[] => {
      const serverGroup = dictMap[typeCode];
      if (serverGroup && Object.keys(serverGroup).length > 0) {
        return Object.entries(serverGroup).map(([value, entry]) => ({
          value,
          label: entry.label || value,
          tone: normalizeTone(entry.tag_color, 'default'),
        }));
      }
      const fallbackGroup = FALLBACK_DICT[typeCode];
      if (!fallbackGroup) return [];
      return Object.entries(fallbackGroup).map(([value, entry]) => ({
        value,
        label: entry.label,
        tone: entry.tone,
      }));
    },
    [dictMap]
  );

  const value = useMemo<DictContextValue>(
    () => ({ dictMap, loading, refreshDicts, tDict, getDictOptions }),
    [dictMap, loading, refreshDicts, tDict, getDictOptions]
  );

  return <DictContext.Provider value={value}>{children}</DictContext.Provider>;
};

export function useDict(): DictContextValue {
  const ctx = useContext(DictContext);
  if (!ctx) {
    return {
      dictMap: {},
      loading: false,
      refreshDicts: async () => {},
      tDict: (_t, v, b) => ({ label: b || String(v ?? '-'), tone: 'default' }),
      getDictOptions: () => [],
    };
  }
  return ctx;
}
