import React, { Suspense, lazy } from 'react';
import { ErrorBoundary } from './components/ErrorBoundary';
import { GlobalErrorBanner } from './components/GlobalErrorBanner';
import { Sidebar } from './components/Sidebar';
import { TopContextBar } from './components/TopContextBar';
import { SettingsDrawer } from './components/ui/SettingsDrawer';
import { ToastViewport } from './components/ui/Toast';
import { AppProvider, useApp } from './context/AppContext';
import { DictProvider } from './context/DictContext';
import { frontendPluginRegistry } from './core/pluginRegistry';
import { registerBuiltinFrontendPlugins } from './plugins/builtinPlugins';

// 启动前注册全部内置前端插件，壳层不再硬编码具体业务页面分支
registerBuiltinFrontendPlugins();

const LoginPage = lazy(() =>
  import('./pages/LoginPage').then((m) => ({ default: m.LoginPage }))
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
            {/* 页面级错误边界：单个插件页面异常时隔离渲染，不引发整站白屏 */}
            <ErrorBoundary
              key={`${activeRoute}-${refreshCounter}`}
              onGoHome={() => navigate('dashboard')}
            >
              <Suspense fallback={<PageSkeleton />}>
                {frontendPluginRegistry.resolvePage(activeRoute)}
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
