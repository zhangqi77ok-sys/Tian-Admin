import React, { Suspense, lazy } from 'react';
import { ErrorBoundary } from './components/ErrorBoundary';
import { GlobalErrorBanner } from './components/GlobalErrorBanner';
import { Sidebar } from './components/Sidebar';
import { TopContextBar } from './components/TopContextBar';
import { SettingsDrawer } from './components/ui/SettingsDrawer';
import { ToastViewport } from './components/ui/Toast';
import { AppProvider, useApp } from './context/AppContext';
import { DictProvider } from './context/DictContext';

const LoginPage = lazy(() =>
  import('./pages/LoginPage').then((m) => ({ default: m.LoginPage }))
);
const DashboardPage = lazy(() =>
  import('./pages/DashboardPage').then((m) => ({ default: m.DashboardPage }))
);
const TenantsOrgPage = lazy(() =>
  import('./pages/TenantsOrgPage').then((m) => ({ default: m.TenantsOrgPage }))
);
const PositionManagePage = lazy(() =>
  import('./pages/PositionManagePage').then((m) => ({ default: m.PositionManagePage }))
);
const MenuManagePage = lazy(() =>
  import('./pages/MenuManagePage').then((m) => ({ default: m.MenuManagePage }))
);
const DictManagePage = lazy(() =>
  import('./pages/DictManagePage').then((m) => ({ default: m.DictManagePage }))
);
const QualificationManagePage = lazy(() =>
  import('./pages/QualificationManagePage').then((m) => ({
    default: m.QualificationManagePage,
  }))
);
const StorageConfigPage = lazy(() =>
  import('./pages/StorageConfigPage').then((m) => ({
    default: m.StorageConfigPage,
  }))
);
const FormManagePage = lazy(() =>
  import('./pages/FormManagePage').then((m) => ({ default: m.FormManagePage }))
);
const WorkflowManagePage = lazy(() =>
  import('./pages/WorkflowManagePage').then((m) => ({ default: m.WorkflowManagePage }))
);
const WorkflowTasksPage = lazy(() =>
  import('./pages/WorkflowTasksPage').then((m) => ({ default: m.WorkflowTasksPage }))
);
const GovernanceSimulatorPage = lazy(() =>
  import('./pages/GovernanceSimulatorPage').then((m) => ({
    default: m.GovernanceSimulatorPage,
  }))
);
const TraceExplorerPage = lazy(() =>
  import('./pages/TraceExplorerPage').then((m) => ({ default: m.TraceExplorerPage }))
);
const IotManagePage = lazy(() =>
  import('./pages/IotManagePage').then((m) => ({ default: m.IotManagePage }))
);
const PlatformKernelPage = lazy(() =>
  import('./pages/PlatformKernelPage').then((m) => ({ default: m.PlatformKernelPage }))
);
const SchedulerManagePage = lazy(() =>
  import('./pages/SchedulerManagePage').then((m) => ({ default: m.SchedulerManagePage }))
);
const AiHubPage = lazy(() =>
  import('./pages/AiHubPage').then((m) => ({ default: m.AiHubPage }))
);
const OpenPlatformPage = lazy(() =>
  import('./pages/OpenPlatformPage').then((m) => ({ default: m.OpenPlatformPage }))
);

const PageSkeleton: React.FC = () => (
  <div aria-busy="true" aria-label="页面模块加载中" className="space-y-3.5 animate-pulse">
    <div className="ant-card h-16 p-4">
      <div className="flex gap-3">
        <div className="h-8 w-52 rounded bg-black/6" />
        <div className="h-8 w-40 rounded bg-black/6" />
        <div className="ml-auto h-8 w-20 rounded bg-black/8" />
      </div>
    </div>
    <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 xl:grid-cols-4">
      {[0, 1, 2, 3].map((i) => (
        <div key={i} className="ant-card h-28 p-4">
          <div className="h-3.5 w-24 rounded bg-black/6" />
          <div className="mt-4 h-7 w-16 rounded bg-black/8" />
          <div className="mt-3 h-3 w-36 rounded bg-black/5" />
        </div>
      ))}
    </div>
    <div className="ant-card h-80 p-4">
      <div className="h-4 w-40 rounded bg-black/8" />
      <div className="mt-4 space-y-2.5">
        {[0, 1, 2, 3, 4].map((row) => (
          <div key={row} className="h-9 rounded bg-black/5" />
        ))}
      </div>
    </div>
  </div>
);

const ConsoleShell: React.FC = () => {
  const { activeRoute, refreshCounter, session, navigate } = useApp();

  if (!session) {
    return (
      <Suspense fallback={<div className="min-h-screen bg-[#f0f2f5]" />}>
        <LoginPage />
      </Suspense>
    );
  }

  return (
    <div className="flex min-h-screen bg-[#f0f2f5] text-black/88">
      <Sidebar />
      <div className="flex min-w-0 flex-1 flex-col">
        <TopContextBar />
        <main className="w-full flex-1 p-4">
          <div key={`${activeRoute}-${refreshCounter}`} className="tian-page-in">
            <ErrorBoundary
              key={`${activeRoute}-${refreshCounter}`}
              onGoHome={() => navigate('dashboard')}
            >
              <Suspense fallback={<PageSkeleton />}>
              {activeRoute === 'dashboard' && <DashboardPage />}
              {(activeRoute === 'tenants' || activeRoute === 'org-grids') && (
                <TenantsOrgPage mode={activeRoute} />
              )}
              {activeRoute === 'positions' && <PositionManagePage />}
              {activeRoute === 'menus' && <MenuManagePage />}
              {activeRoute === 'dicts' && <DictManagePage />}
              {activeRoute === 'qualifications' && <QualificationManagePage />}
              {activeRoute === 'storage' && <StorageConfigPage />}
              {(activeRoute === 'users' ||
                activeRoute === 'roles' ||
                activeRoute === 'sod-delegations' ||
                activeRoute === 'simulator') && (
                <GovernanceSimulatorPage mode={activeRoute} />
              )}
              {(activeRoute === 'traces' || activeRoute === 'audit-logs') && (
                <TraceExplorerPage mode={activeRoute} />
              )}
              {activeRoute === 'forms' && <FormManagePage />}
              {activeRoute === 'workflows' && <WorkflowManagePage />}
              {activeRoute === 'wf_tasks' && <WorkflowTasksPage />}
              {activeRoute === 'iot' && <IotManagePage />}
              {activeRoute === 'platform-kernel' && <PlatformKernelPage />}
              {activeRoute === 'scheduler' && <SchedulerManagePage />}
              {activeRoute === 'ai-hub' && <AiHubPage />}
              {activeRoute === 'open-platform' && <OpenPlatformPage />}
              </Suspense>
            </ErrorBoundary>
          </div>
        </main>
      </div>
      <SettingsDrawer />
      <GlobalErrorBanner />
      <ToastViewport />
    </div>
  );
};

export const App: React.FC = () => (
  <AppProvider>
    <DictProvider>
      <ConsoleShell />
    </DictProvider>
  </AppProvider>
);

export default App;
