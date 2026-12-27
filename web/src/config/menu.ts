import type { RouteId } from '../types/api';

export interface MenuLeaf {
  id: RouteId;
  label: string;
  groupId: string;
  groupLabel: string;
  icon: string;
  pinned?: boolean;
  keywords: string[];
}

export interface MenuGroup {
  id: string;
  label: string;
  icon: string;
  children?: MenuLeaf[];
  routeId?: RouteId;
}

export const MENU_GROUPS: MenuGroup[] = [
  {
    id: 'workspace',
    label: '工作台',
    icon: 'LayoutDashboard',
    routeId: 'dashboard',
  },
  {
    id: 'system',
    label: '系统管理',
    icon: 'Settings2',
    children: [
      {
        id: 'tenants',
        label: '租户管理',
        groupId: 'system',
        groupLabel: '系统管理',
        icon: 'Building2',
        keywords: ['tenant', 'group', '租户', '子公司', '单位'],
      },
      {
        id: 'org-grids',
        label: '部门管理',
        groupId: 'system',
        groupLabel: '系统管理',
        icon: 'Trees',
        keywords: ['department', 'org', '部门', '组织'],
      },
      {
        id: 'positions',
        label: '岗位管理',
        groupId: 'system',
        groupLabel: '系统管理',
        icon: 'Briefcase',
        keywords: ['position', 'post', '岗位', '职位'],
      },
      {
        id: 'users',
        label: '用户管理',
        groupId: 'system',
        groupLabel: '系统管理',
        icon: 'Users',
        keywords: ['user', 'offboard', '用户', '离职', '账号'],
      },
      {
        id: 'qualifications',
        label: '资质管理',
        groupId: 'system',
        groupLabel: '系统管理',
        icon: 'FileCheck2',
        keywords: ['qualification', 'cert', 'abac', '资质', '证书', '有效期'],
      },
      {
        id: 'roles',
        label: '角色管理',
        groupId: 'system',
        groupLabel: '系统管理',
        icon: 'ShieldCheck',
        keywords: ['role', 'rbac', 'scope', 'mask', '角色', '数据权限', '脱敏'],
      },
      {
        id: 'menus',
        label: '菜单管理',
        groupId: 'system',
        groupLabel: '系统管理',
        icon: 'ListTree',
        keywords: ['menu', 'route', '菜单', '权限按钮'],
      },
      {
        id: 'dicts',
        label: '字典管理',
        groupId: 'system',
        groupLabel: '系统管理',
        icon: 'BookOpen',
        keywords: ['dict', 'dictionary', '字典', '树形字典', '码表'],
      },
      {
        id: 'storage',
        label: '上传配置',
        groupId: 'system',
        groupLabel: '系统管理',
        icon: 'HardDrive',
        keywords: ['storage', 'upload', 'minio', 'oss', 'cos', 's3', '上传', '存储', '附件'],
      },
    ],
  },
  {
    id: 'governance',
    label: '权限治理',
    icon: 'Scale',
    children: [
      {
        id: 'sod-delegations',
        label: '互斥规则与代理',
        groupId: 'governance',
        groupLabel: '权限治理',
        icon: 'GitCompareArrows',
        keywords: ['sod', 'delegation', '互斥规则', '代理', '职责分离'],
      },
      {
        id: 'simulator',
        label: '权限检测工具',
        groupId: 'governance',
        groupLabel: '权限治理',
        icon: 'FlaskConical',
        keywords: ['simulator', 'check', '权限检测', '排查'],
      },
    ],
  },
  {
    id: 'lowcode',
    label: '低代码引擎',
    icon: 'Boxes',
    children: [
      {
        id: 'forms',
        label: '动态表单管理',
        groupId: 'lowcode',
        groupLabel: '低代码引擎',
        icon: 'FileSpreadsheet',
        keywords: ['form', 'formily', 'json schema', '表单', '动态表单'],
      },
      {
        id: 'workflows',
        label: '流程引擎管理',
        groupId: 'lowcode',
        groupLabel: '低代码引擎',
        icon: 'GitBranch',
        keywords: ['workflow', 'flow', 'dag', '流程', '审批流'],
      },
      {
        id: 'wf_tasks',
        label: '我的审批任务',
        groupId: 'lowcode',
        groupLabel: '低代码引擎',
        icon: 'CheckSquare',
        keywords: ['task', 'todo', 'approve', '待办', '已办', '审批'],
      },
    ],
  },
  {
    id: 'iot_dir',
    label: '物联网中心',
    icon: 'Cpu',
    children: [
      {
        id: 'iot',
        label: '设备与遥测',
        groupId: 'iot_dir',
        groupLabel: '物联网中心',
        icon: 'Cpu',
        keywords: ['iot', 'device', 'sensor', 'telemetry', '物联网', '设备', '遥测', '告警'],
      },
    ],
  },
  {
    id: 'platform_v2',
    label: '平台微内核',
    icon: 'Layers',
    children: [
      {
        id: 'platform-kernel',
        label: '平台配置与插件',
        groupId: 'platform_v2',
        groupLabel: '平台微内核',
        icon: 'Database',
        keywords: ['config', 'hot reload', 'sharding', 'plugin', '配置中心', '分库分表', '插件'],
      },
      {
        id: 'scheduler',
        label: '分布式定时任务',
        groupId: 'platform_v2',
        groupLabel: '平台微内核',
        icon: 'Clock',
        keywords: ['cron', 'scheduler', 'job', 'fanout', '定时任务', '调度'],
      },
      {
        id: 'ai-assistant',
        label: 'AI 智能助手',
        groupId: 'platform_v2',
        groupLabel: '平台微内核',
        icon: 'Bot',
        keywords: ['ai', 'chat', 'assistant', '智能助手', '对话', '问答'],
      },
      {
        id: 'ai-hub',
        label: 'AI 智能中枢',
        groupId: 'platform_v2',
        groupLabel: '平台微内核',
        icon: 'Sparkles',
        keywords: ['ai', 'rag', 'mcp', 'hitl', 'llm', '人工智能', '大模型', '管理'],
      },
      {
        id: 'ai-eval',
        label: 'AI 智能评测',
        groupId: 'platform_v2',
        groupLabel: '平台微内核',
        icon: 'Award',
        keywords: ['eval', 'benchmark', '评测', '回归', '测试'],
      },
      {
        id: 'open-platform',
        label: '开放平台与安全',
        groupId: 'platform_v2',
        groupLabel: '平台微内核',
        icon: 'KeyRound',
        keywords: ['openapi', 'ak', 'sk', 'allowlist', 'rate limit', '开放平台', '白名单', '限流'],
      },
    ],
  },
  {
    id: 'monitor',
    label: '系统监控',
    icon: 'Activity',
    children: [
      {
        id: 'traces',
        label: '全链路追踪',
        groupId: 'monitor',
        groupLabel: '系统监控',
        icon: 'Waypoints',
        keywords: ['trace', 'span', 'waterfall', '链路', '瀑布流'],
      },
      {
        id: 'audit-logs',
        label: '审计日志',
        groupId: 'monitor',
        groupLabel: '系统监控',
        icon: 'FileCheck2',
        keywords: ['audit', 'sha256', 'hash', '审计', '哈希链'],
      },
    ],
  },
];

const LEAF_ROUTE_MAP: Partial<Record<RouteId, MenuLeaf>> = {};
for (const group of MENU_GROUPS) {
  for (const child of group.children ?? []) {
    LEAF_ROUTE_MAP[child.id] = child;
  }
}

export const ALL_ROUTES: Partial<Record<RouteId, MenuLeaf>> & { dashboard: MenuLeaf } = {
  dashboard: {
    id: 'dashboard',
    label: '首页',
    groupId: 'workspace',
    groupLabel: '工作台',
    icon: 'LayoutDashboard',
    pinned: true,
    keywords: ['dashboard', 'home', '工作台', '首页', '总览'],
  },
  ...LEAF_ROUTE_MAP,
};

export const ALL_ROUTE_LIST: MenuLeaf[] = Object.values(ALL_ROUTES).filter(
  (v): v is MenuLeaf => Boolean(v)
);

export function isValidRouteId(key?: string | null): key is RouteId {
  return Boolean(key && key in ALL_ROUTES);
}
