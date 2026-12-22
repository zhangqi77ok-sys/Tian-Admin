import React, { useMemo, useState } from 'react';
import {
  ArrowRightLeft,
  ChevronDown,
  ChevronRight,
  Database,
  KeyRound,
  Lock,
  LogOut,
  Maximize2,
  Minimize2,
  PanelLeftClose,
  PanelLeftOpen,
  RefreshCw,
  Search,
  Settings,
} from 'lucide-react';
import { ALL_ROUTES, ALL_ROUTE_LIST } from '../config/menu';
import { useApp } from '../context/AppContext';
import { ModalDialog } from './ModalDialog';
import { Button } from './ui/Button';
import { StatusTag } from './ui/StatusTag';
import { TagsView } from './ui/TagsView';
import { apiClient } from '../lib/apiClient';

/**
 * Clean Production Dual-Row Enterprise Header (RuoYi-Vue / JeecgBoot):
 * - Row 1 (50px Navbar): Collapse toggle, Breadcrumb, Menu Search, Refresh, Fullscreen, HITL Bell, Settings, User Avatar Dropdown.
 * - Row 2 (36px TagsView): Multi-tab opened pages strip.
 */
export const TopContextBar: React.FC = () => {
  const {
    activeRoute,
    navigate,
    refreshActiveTab,
    sidebarCollapsed,
    setSidebarCollapsed,
    setSettingsDrawerOpen,
    session,
    snapshot,
    currentUser,
    accessibleTenants,
    allTenants,
    authLoading,
    switchTenant,
    logout,
    notifySuccess,
  } = useApp();

  const [menuQuery, setMenuQuery] = useState('');
  const [searchFocused, setSearchFocused] = useState(false);
  const [userMenuOpen, setUserMenuOpen] = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);

  // Change Password Modal
  const [pwdOpen, setPwdOpen] = useState(false);
  const [oldPwd, setOldPwd] = useState('');
  const [newPwd, setNewPwd] = useState('');
  const [confirmPwd, setConfirmPwd] = useState('');
  const [pwdSaving, setPwdSaving] = useState(false);
  const [pwdError, setPwdError] = useState<string | null>(null);

  const handleChangePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    setPwdError(null);
    if (newPwd.length < 6) {
      setPwdError('新密码长度至少 6 位');
      return;
    }
    if (newPwd !== confirmPwd) {
      setPwdError('两次输入的新密码不一致');
      return;
    }
    setPwdSaving(true);
    try {
      const res = await apiClient.post(
        '/iam-api/api/v1/auth/change-password',
        { old_password: oldPwd, new_password: newPwd },
        { operationName: 'POST /api/v1/auth/change-password' }
      );
      setPwdOpen(false);
      setOldPwd('');
      setNewPwd('');
      setConfirmPwd('');
      notifySuccess('密码修改成功，请妥善保管新密码', res.traceId);
    } catch (err) {
      setPwdError(err instanceof Error ? err.message : '修改密码失败');
    } finally {
      setPwdSaving(false);
    }
  };

  const routeMeta = ALL_ROUTES[activeRoute];
  const currentTenant = allTenants.find((t) => t.id === session?.effective_tenant_id);
  const rootTenant = allTenants.find((t) => t.id === session?.root_tenant_id);

  const switchableTenants = useMemo(() => {
    if (currentUser?.is_super_admin && allTenants.length > 0) {
      return allTenants.map((t) => ({
        tenant_id: t.id,
        name: t.name,
        code: t.code,
        tenant_type: t.tenant_type_label || t.tenant_type,
      }));
    }
    return accessibleTenants.map((t) => ({
      tenant_id: t.tenant_id,
      name: t.name,
      code: t.code,
      tenant_type: t.tenant_type,
    }));
  }, [currentUser?.is_super_admin, allTenants, accessibleTenants]);

  const filteredMenu = useMemo(() => {
    const q = menuQuery.trim().toLowerCase();
    if (!q) return ALL_ROUTE_LIST.slice(0, 7);
    return ALL_ROUTE_LIST.filter(
      (item) =>
        item.label.toLowerCase().includes(q) ||
        item.groupLabel.toLowerCase().includes(q) ||
        item.keywords.some((kw) => kw.toLowerCase().includes(q))
    );
  }, [menuQuery]);

  const toggleFullscreen = () => {
    if (!document.fullscreenElement) {
      void document.documentElement.requestFullscreen?.().then(() => setIsFullscreen(true));
    } else {
      void document.exitFullscreen?.().then(() => setIsFullscreen(false));
    }
  };

  const displayName = currentUser?.display_name || currentUser?.username || '管理员';
  const avatarInitial = displayName.slice(0, 1).toUpperCase();

  return (
    <header className="sticky top-0 z-30 bg-white">
      <div className="flex h-[50px] items-center justify-between gap-3 border-b border-[#f0f0f0] px-4">
        {/* Left: Collapse Toggle + Breadcrumb */}
        <div className="flex min-w-0 items-center gap-3">
          <button
            type="button"
            onClick={() => setSidebarCollapsed((c) => !c)}
            aria-label={sidebarCollapsed ? '展开侧边栏' : '收起侧边栏'}
            className="inline-flex h-8 w-8 items-center justify-center rounded-[6px] text-black/65 transition-colors hover:bg-[#f5f5f5] hover:text-black"
          >
            {sidebarCollapsed ? (
              <PanelLeftOpen className="h-[18px] w-[18px]" />
            ) : (
              <PanelLeftClose className="h-[18px] w-[18px]" />
            )}
          </button>

          <nav aria-label="面包屑导航" className="hidden items-center gap-1.5 text-[13px] sm:flex">
            <button
              type="button"
              onClick={() => navigate('dashboard')}
              className="text-black/50 transition-colors hover:text-black/85"
            >
              首页
            </button>
            {routeMeta && routeMeta.id !== 'dashboard' && (
              <>
                <ChevronRight className="h-3.5 w-3.5 text-black/30" />
                <span className="text-black/50">{routeMeta.groupLabel}</span>
                <ChevronRight className="h-3.5 w-3.5 text-black/30" />
                <span className="font-medium text-black/88">{routeMeta.label}</span>
              </>
            )}
          </nav>
        </div>

        {/* Right: Quick Search, Refresh, Fullscreen, HITL Bell, Settings, User Avatar Dropdown */}
        <div className="flex items-center gap-1.5">
          <div className="relative hidden md:block">
            <Search className="pointer-events-none absolute top-2 left-2.5 h-3.5 w-3.5 text-black/40" />
            <input
              type="search"
              value={menuQuery}
              onFocus={() => setSearchFocused(true)}
              onBlur={() => window.setTimeout(() => setSearchFocused(false), 180)}
              onChange={(e) => setMenuQuery(e.target.value)}
              placeholder="快捷搜索菜单…"
              aria-label="快捷搜索菜单"
              className="ant-input h-8 w-44 pr-2.5 pl-8 text-[12.5px] transition-all focus:w-56"
            />
            {searchFocused && (
              <div className="tian-pop-in absolute right-0 z-40 mt-1 w-60 rounded-[6px] border border-[#f0f0f0] bg-white py-1 shadow-lg">
                {filteredMenu.length === 0 ? (
                  <div className="px-3 py-2 text-[12px] text-black/45">无匹配菜单项</div>
                ) : (
                  filteredMenu.map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      onMouseDown={(e) => {
                        e.preventDefault();
                        navigate(item.id);
                        setMenuQuery('');
                        setSearchFocused(false);
                      }}
                      className="flex w-full items-center justify-between px-3 py-1.5 text-left text-[12.5px] text-black/80 hover:bg-[#f5f5f5]"
                    >
                      <span>{item.label}</span>
                      <span className="text-[11px] text-black/40">{item.groupLabel}</span>
                    </button>
                  ))
                )}
              </div>
            )}
          </div>

          <button
            type="button"
            onClick={refreshActiveTab}
            title="刷新当前页签"
            aria-label="刷新当前页签"
            className="inline-flex h-8 w-8 items-center justify-center rounded-[6px] text-black/65 hover:bg-[#f5f5f5] hover:text-black"
          >
            <RefreshCw className="h-4 w-4" />
          </button>

          <button
            type="button"
            onClick={toggleFullscreen}
            title={isFullscreen ? '退出全屏' : '全屏模式'}
            aria-label={isFullscreen ? '退出全屏' : '全屏模式'}
            className="hidden h-8 w-8 items-center justify-center rounded-[6px] text-black/65 hover:bg-[#f5f5f5] hover:text-black sm:inline-flex"
          >
            {isFullscreen ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
          </button>

          <button
            type="button"
            onClick={() => setSettingsDrawerOpen(true)}
            title="主题与布局设置"
            aria-label="主题与布局设置"
            className="inline-flex h-8 w-8 items-center justify-center rounded-[6px] text-black/65 hover:bg-[#f5f5f5] hover:text-black"
          >
            <Settings className="h-4 w-4" />
          </button>

          <div className="mx-1 h-4 w-[1px] bg-[#f0f0f0]" />

          {/* Clean Production User Avatar Dropdown (No Demo Persona Clutter!) */}
          <div className="relative">
            <button
              type="button"
              onClick={() => setUserMenuOpen((v) => !v)}
              className="flex items-center gap-2 rounded-[6px] px-2 py-1 text-[13px] transition-colors hover:bg-[#f5f5f5]"
            >
              <span
                className="flex h-7 w-7 items-center justify-center rounded-full text-[12px] font-semibold text-white"
                style={{ backgroundColor: 'var(--brand-primary)' }}
              >
                {avatarInitial}
              </span>
              <span className="hidden max-w-[120px] truncate font-medium text-black/85 sm:inline">
                {displayName}
              </span>
              <ChevronDown className="h-3.5 w-3.5 text-black/45" />
            </button>

            {userMenuOpen && (
              <>
                <div className="fixed inset-0 z-30" onClick={() => setUserMenuOpen(false)} />
                <div className="tian-pop-in absolute right-0 z-40 mt-1.5 w-[310px] max-w-[92vw] overflow-hidden rounded-[8px] border border-[#e8e8e8] bg-white shadow-xl">
                  {session && (
                    <div className="border-b border-[#f0f0f0] bg-[#fafafa] p-3.5">
                      <div className="flex items-center justify-between gap-2">
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5">
                            <span className="truncate text-[13.5px] font-semibold text-black/88">
                              {displayName}
                            </span>
                            {currentUser?.is_super_admin && (
                              <StatusTag tone="purple">超管</StatusTag>
                            )}
                          </div>
                          <div className="mt-0.5 truncate text-[12px] text-black/50">
                            {currentTenant?.name || '平台管理中心'}
                            {rootTenant && rootTenant.id !== currentTenant?.id
                              ? ` · ${rootTenant.name}`
                              : ''}
                          </div>
                        </div>
                        <StatusTag tone="green" dot>
                          在线
                        </StatusTag>
                      </div>
                      <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
                        <StatusTag tone="cyan" mono>
                          <Database className="h-3 w-3" />
                          {session.db_shard_key}
                        </StatusTag>
                        <StatusTag tone="blue" mono>
                          <KeyRound className="h-3 w-3" />
                          perm_v{snapshot?.perm_version ?? session.perm_version}
                        </StatusTag>
                      </div>
                    </div>
                  )}

                  {session && switchableTenants.length > 1 && (
                    <div className="border-b border-[#f0f0f0] p-3">
                      <label
                        htmlFor="nav-tenant-switch"
                        className="mb-1.5 flex items-center gap-1.5 text-[12px] font-semibold text-black/65"
                      >
                        <ArrowRightLeft className="h-3 w-3" />
                        切换当前工作单位 / 租户
                      </label>
                      <select
                        id="nav-tenant-switch"
                        disabled={authLoading}
                        value={session.effective_tenant_id}
                        onChange={(e) => {
                          const val = e.target.value;
                          if (val && val !== session.effective_tenant_id) {
                            setUserMenuOpen(false);
                            void switchTenant(val).catch(() => {});
                          }
                        }}
                        className="ant-input h-8 w-full px-2.5 text-[12.5px]"
                      >
                        {switchableTenants.map((t) => (
                          <option key={t.tenant_id} value={t.tenant_id}>
                            {t.name} ({t.code})
                          </option>
                        ))}
                      </select>
                    </div>
                  )}

                  <div className="space-y-1 p-2">
                    <button
                      type="button"
                      onClick={() => {
                        setUserMenuOpen(false);
                        setPwdError(null);
                        setOldPwd('');
                        setNewPwd('');
                        setConfirmPwd('');
                        setPwdOpen(true);
                      }}
                      className="flex w-full items-center justify-center gap-1.5 rounded-[6px] py-2 text-[13px] font-medium text-black/75 transition-colors hover:bg-[#f5f5f5]"
                    >
                      <Lock className="h-3.5 w-3.5" />
                      修改密码
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setUserMenuOpen(false);
                        logout();
                      }}
                      className="flex w-full items-center justify-center gap-1.5 rounded-[6px] py-2 text-[13px] font-medium text-[#cf1322] transition-colors hover:bg-[#fff2f0]"
                    >
                      <LogOut className="h-3.5 w-3.5" />
                      退出登录
                    </button>
                  </div>
                </div>
              </>
            )}
          </div>
        </div>
      </div>

      <TagsView />

      <ModalDialog
        open={pwdOpen}
        onClose={() => setPwdOpen(false)}
        title="修改登录密码"
        subtitle="修改后当前账号将使用新密码登录"
      >
        <form onSubmit={handleChangePassword} className="space-y-3.5 text-[13px]">
          {pwdError && (
            <div className="rounded-[6px] border border-[#ffccc7] bg-[#fff2f0] px-3 py-2 text-[12.5px] text-[#cf1322]">
              {pwdError}
            </div>
          )}
          <div>
            <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="cp-old">
              原密码
            </label>
            <input
              id="cp-old"
              type="password"
              required
              autoFocus
              value={oldPwd}
              onChange={(e) => setOldPwd(e.target.value)}
              className="ant-input h-8.5 w-full px-3"
            />
          </div>
          <div>
            <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="cp-new">
              新密码
            </label>
            <input
              id="cp-new"
              type="password"
              required
              minLength={6}
              value={newPwd}
              onChange={(e) => setNewPwd(e.target.value)}
              placeholder="至少 6 位"
              className="ant-input h-8.5 w-full px-3"
            />
          </div>
          <div>
            <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="cp-cfm">
              确认新密码
            </label>
            <input
              id="cp-cfm"
              type="password"
              required
              minLength={6}
              value={confirmPwd}
              onChange={(e) => setConfirmPwd(e.target.value)}
              className="ant-input h-8.5 w-full px-3"
            />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="default" size="md" onClick={() => setPwdOpen(false)}>
              取消
            </Button>
            <Button type="submit" variant="primary" size="md" loading={pwdSaving}>
              {pwdSaving ? '提交中…' : '确认修改'}
            </Button>
          </div>
        </form>
      </ModalDialog>
    </header>
  );
};
