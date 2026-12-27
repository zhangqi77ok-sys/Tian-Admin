import { lazy } from 'react';
import { frontendPluginRegistry } from '../core/pluginRegistry';

// 按插件域拆分的懒加载页面组件（Vite 自动分包，首屏仅加载当前访问模块）
const DashboardPage = lazy(() =>
  import('../pages/DashboardPage').then((m) => ({ default: m.DashboardPage }))
);
const TenantsOrgPage = lazy(() =>
  import('../pages/TenantsOrgPage').then((m) => ({ default: m.TenantsOrgPage }))
);
const PositionManagePage = lazy(() =>
  import('../pages/PositionManagePage').then((m) => ({ default: m.PositionManagePage }))
);
const MenuManagePage = lazy(() =>
  import('../pages/MenuManagePage').then((m) => ({ default: m.MenuManagePage }))
);
const DictManagePage = lazy(() =>
  import('../pages/DictManagePage').then((m) => ({ default: m.DictManagePage }))
);
const QualificationManagePage = lazy(() =>
  import('../pages/QualificationManagePage').then((m) => ({
    default: m.QualificationManagePage,
  }))
);
const StorageConfigPage = lazy(() =>
  import('../pages/StorageConfigPage').then((m) => ({ default: m.StorageConfigPage }))
);
const FormManagePage = lazy(() =>
  import('../pages/FormManagePage').then((m) => ({ default: m.FormManagePage }))
);
const WorkflowManagePage = lazy(() =>
  import('../pages/WorkflowManagePage').then((m) => ({ default: m.WorkflowManagePage }))
);
const WorkflowTasksPage = lazy(() =>
  import('../pages/WorkflowTasksPage').then((m) => ({ default: m.WorkflowTasksPage }))
);
const GovernanceSimulatorPage = lazy(() =>
  import('../pages/GovernanceSimulatorPage').then((m) => ({
    default: m.GovernanceSimulatorPage,
  }))
);
const TraceExplorerPage = lazy(() =>
  import('../pages/TraceExplorerPage').then((m) => ({ default: m.TraceExplorerPage }))
);
const IotManagePage = lazy(() =>
  import('../pages/IotManagePage').then((m) => ({ default: m.IotManagePage }))
);
const PlatformKernelPage = lazy(() =>
  import('../pages/PlatformKernelPage').then((m) => ({ default: m.PlatformKernelPage }))
);
const SchedulerManagePage = lazy(() =>
  import('../pages/SchedulerManagePage').then((m) => ({ default: m.SchedulerManagePage }))
);
const AiAssistantPage = lazy(() =>
  import('../pages/AiAssistantPage').then((m) => ({ default: m.AiAssistantPage }))
);
const AiHubPage = lazy(() =>
  import('../pages/AiHubPage').then((m) => ({ default: m.AiHubPage }))
);
const AiEvalPage = lazy(() =>
  import('../pages/AiEvalPage').then((m) => ({ default: m.AiEvalPage }))
);
const OpenPlatformPage = lazy(() =>
  import('../pages/OpenPlatformPage').then((m) => ({ default: m.OpenPlatformPage }))
);

let initialized = false;

/**
 * 统一注册所有内置前端插件（幂等，仅执行一次）。
 * 后续接入行业模块（如 EHS 安全生产）只需在此追加一个 register(...) 即可。
 */
export function registerBuiltinFrontendPlugins(): void {
  if (initialized) return;
  initialized = true;

  frontendPluginRegistry
    .register({
      id: 'core-iam',
      name: '工作台与零信任组织权限',
      tier: 'L0_KERNEL',
      routes: {
        dashboard: () => <DashboardPage />,
        tenants: () => <TenantsOrgPage mode="tenants" />,
        'org-grids': () => <TenantsOrgPage mode="org-grids" />,
        positions: () => <PositionManagePage />,
        menus: () => <MenuManagePage />,
        dicts: () => <DictManagePage />,
        qualifications: () => <QualificationManagePage />,
        users: () => <GovernanceSimulatorPage mode="users" />,
        roles: () => <GovernanceSimulatorPage mode="roles" />,
        'sod-delegations': () => <GovernanceSimulatorPage mode="sod-delegations" />,
        simulator: () => <GovernanceSimulatorPage mode="simulator" />,
      },
    })
    .register({
      id: 'core-storage',
      name: '多渠道对象存储',
      tier: 'L1_MODULE',
      routes: {
        storage: () => <StorageConfigPage />,
      },
    })
    .register({
      id: 'lowcode-engine',
      name: '低代码表单与审批流引擎',
      tier: 'L1_MODULE',
      routes: {
        forms: () => <FormManagePage />,
        workflows: () => <WorkflowManagePage />,
        wf_tasks: () => <WorkflowTasksPage />,
      },
    })
    .register({
      id: 'iot-center',
      name: '物联网接入与遥测中心',
      tier: 'L2_VERTICAL',
      routes: {
        iot: () => <IotManagePage />,
      },
    })
    .register({
      id: 'platform-ops',
      name: '可观测性、调度、AI 与开放平台',
      tier: 'L1_MODULE',
      routes: {
        traces: () => <TraceExplorerPage mode="traces" />,
        'audit-logs': () => <TraceExplorerPage mode="audit-logs" />,
        'platform-kernel': () => <PlatformKernelPage />,
        scheduler: () => <SchedulerManagePage />,
        'ai-assistant': () => <AiAssistantPage />,
        'ai-hub': () => <AiHubPage />,
        'ai-eval': () => <AiEvalPage />,
        'open-platform': () => <OpenPlatformPage />,
      },
    });
}
