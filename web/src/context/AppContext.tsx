import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from 'react';
import { isValidRouteId } from '../config/menu';
import { apiClient } from '../lib/apiClient';
import type {
  AccessibleTenantOut,
  ApiErrorEvent,
  CompiledAuthzSnapshot,
  HitlRequest,
  LoginRequest,
  MenuOut,
  MeSnapshotResponse,
  RequestLogEntry,
  RouteId,
  TenantOut,
  ThemeSettings,
  TokenPairResponse,
  UserOut,
} from '../types/api';

interface AppContextValue {
  // Multi-tab Route Navigation (RuoYi / JeecgBoot TagsView)
  activeRoute: RouteId;
  activeTab: RouteId;
  setActiveTab: (route: RouteId) => void;
  openTabs: RouteId[];
  navigate: (route: RouteId) => void;
  closeTab: (route: RouteId) => void;
  closeOtherTabs: () => void;
  closeAllTabs: () => void;
  refreshCounter: number;
  refreshActiveTab: () => void;

  // Dynamic Backend Authorized Menu Tree
  authorizedMenus: MenuOut[];
  refreshMenus: () => Promise<void>;

  // Trace Explorer deep link
  selectedTraceId: string | null;
  setSelectedTraceId: (traceId: string | null) => void;
  inspectTrace: (traceId: string) => void;

  // Layout & Theme Settings
  sidebarCollapsed: boolean;
  setSidebarCollapsed: React.Dispatch<React.SetStateAction<boolean>>;
  settingsDrawerOpen: boolean;
  setSettingsDrawerOpen: (open: boolean) => void;
  themeSettings: ThemeSettings;
  updateThemeSettings: (patch: Partial<ThemeSettings>) => void;

  // Auth & Tenant Context
  session: TokenPairResponse | null;
  snapshot: CompiledAuthzSnapshot | null;
  signedInternalContext: string | null;
  currentUser: UserOut | null;
  accessibleTenants: AccessibleTenantOut[];
  allTenants: TenantOut[];
  authLoading: boolean;
  pendingHitlCount: number;
  refreshPendingHitlCount: () => Promise<void>;

  login: (payload: LoginRequest) => Promise<void>;
  switchTenant: (targetTenantId: string) => Promise<void>;
  refreshSnapshot: (targetTenantId?: string) => Promise<void>;
  refreshTenants: () => Promise<void>;
  logout: () => void;
  authExpiredMessage: string | null;
  clearAuthExpiredMessage: () => void;

  // Telemetry & Global Feedback
  requestLogs: RequestLogEntry[];
  clearRequestLogs: () => void;
  errorQueue: ApiErrorEvent[];
  dismissError: (id: string) => void;
  clearErrors: () => void;
  notifySuccess: (message: string, traceId?: string) => void;
  successToast: { id: string; message: string; traceId?: string } | null;
  dismissSuccess: () => void;
}

const AppContext = createContext<AppContextValue | null>(null);

const STORAGE_KEY = 'ehs_admin_console_session_v2';
const THEME_STORAGE_KEY = 'ehs_admin_console_theme_v1';

const DEFAULT_THEME: ThemeSettings = {
  sidebarTheme: 'dark',
  accent: 'blue',
  density: 'default',
  showTagsView: true,
};

function loadSavedTheme(): ThemeSettings {
  try {
    const raw = localStorage.getItem(THEME_STORAGE_KEY);
    if (raw) {
      return { ...DEFAULT_THEME, ...(JSON.parse(raw) as Partial<ThemeSettings>) };
    }
  } catch {
    // ignore storage errors
  }
  return DEFAULT_THEME;
}

const ROUTE_STORAGE_KEY = 'tian_active_route';
const TABS_STORAGE_KEY = 'tian_open_tabs';

function loadInitialRoute(): RouteId {
  try {
    const hashRoute = window.location.hash.replace(/^#\/?/, '').split('?')[0];
    if (isValidRouteId(hashRoute)) return hashRoute;
    const saved = sessionStorage.getItem(ROUTE_STORAGE_KEY);
    if (isValidRouteId(saved)) return saved;
  } catch {
    // ignore storage errors
  }
  return 'dashboard';
}

function loadInitialTabs(initialRoute: RouteId): RouteId[] {
  try {
    const raw = sessionStorage.getItem(TABS_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as unknown;
      if (Array.isArray(parsed)) {
        const valid = parsed.filter((t): t is RouteId => typeof t === 'string' && isValidRouteId(t));
        const merged = Array.from(new Set<RouteId>(['dashboard', ...valid, initialRoute]));
        return merged;
      }
    }
  } catch {
    // ignore storage errors
  }
  return initialRoute === 'dashboard' ? ['dashboard'] : ['dashboard', initialRoute];
}

export const AppProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [activeRoute, setActiveRoute] = useState<RouteId>(loadInitialRoute);
  const [openTabs, setOpenTabs] = useState<RouteId[]>(() => loadInitialTabs(loadInitialRoute()));
  const [refreshCounter, setRefreshCounter] = useState(0);
  const [selectedTraceId, setSelectedTraceId] = useState<string | null>(null);

  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [settingsDrawerOpen, setSettingsDrawerOpen] = useState(false);
  const [themeSettings, setThemeSettings] = useState<ThemeSettings>(loadSavedTheme);

  const [session, setSession] = useState<TokenPairResponse | null>(null);
  const [snapshot, setSnapshot] = useState<CompiledAuthzSnapshot | null>(null);
  const [signedInternalContext, setSignedInternalContext] = useState<string | null>(null);
  const [currentUser, setCurrentUser] = useState<UserOut | null>(null);
  const [accessibleTenants, setAccessibleTenants] = useState<AccessibleTenantOut[]>([]);
  const [allTenants, setAllTenants] = useState<TenantOut[]>([]);
  const [authorizedMenus, setAuthorizedMenus] = useState<MenuOut[]>([]);
  const [authLoading, setAuthLoading] = useState(false);
  const [pendingHitlCount, setPendingHitlCount] = useState(0);
  const [authExpiredMessage, setAuthExpiredMessage] = useState<string | null>(null);

  const [requestLogs, setRequestLogs] = useState<RequestLogEntry[]>([]);
  const [errorQueue, setErrorQueue] = useState<ApiErrorEvent[]>([]);
  const [successToast, setSuccessToast] = useState<{
    id: string;
    message: string;
    traceId?: string;
  } | null>(null);

  useEffect(() => {
    document.documentElement.setAttribute('data-accent', themeSettings.accent);
    try {
      localStorage.setItem(THEME_STORAGE_KEY, JSON.stringify(themeSettings));
    } catch {
      // ignore
    }
  }, [themeSettings]);

  const updateThemeSettings = useCallback((patch: Partial<ThemeSettings>) => {
    setThemeSettings((prev) => ({ ...prev, ...patch }));
  }, []);

  useEffect(() => {
    const unsubLogs = apiClient.subscribeLogs((logs) => setRequestLogs(logs));
    const unsubErrors = apiClient.subscribeErrors((err) => {
      setErrorQueue((prev) => [err, ...prev.filter((item) => item.id !== err.id)].slice(0, 5));
    });
    return () => {
      unsubLogs();
      unsubErrors();
    };
  }, []);

  useEffect(() => {
    try {
      sessionStorage.setItem(ROUTE_STORAGE_KEY, activeRoute);
      sessionStorage.setItem(TABS_STORAGE_KEY, JSON.stringify(openTabs));
      const desiredHash = `#/${activeRoute}`;
      if (window.location.hash !== desiredHash) {
        window.history.replaceState(null, '', desiredHash);
      }
    } catch {
      // ignore storage/history errors
    }
  }, [activeRoute, openTabs]);

  useEffect(() => {
    const onHashChange = () => {
      const hashRoute = window.location.hash.replace(/^#\/?/, '').split('?')[0];
      if (isValidRouteId(hashRoute)) {
        setActiveRoute(hashRoute);
        setOpenTabs((prev) => (prev.includes(hashRoute) ? prev : [...prev, hashRoute]));
      }
    };
    window.addEventListener('hashchange', onHashChange);
    return () => window.removeEventListener('hashchange', onHashChange);
  }, []);

  const navigate = useCallback((route: RouteId) => {
    setActiveRoute(route);
    setOpenTabs((prev) => (prev.includes(route) ? prev : [...prev, route]));
    setRefreshCounter((c) => c + 1);
  }, []);

  const closeTab = useCallback(
    (route: RouteId) => {
      if (route === 'dashboard') return;
      setOpenTabs((prev) => {
        const idx = prev.indexOf(route);
        const next = prev.filter((t) => t !== route);
        if (activeRoute === route) {
          const fallback = next[Math.max(0, idx - 1)] || 'dashboard';
          setActiveRoute(fallback);
        }
        return next.length > 0 ? next : ['dashboard'];
      });
    },
    [activeRoute]
  );

  const closeOtherTabs = useCallback(() => {
    setOpenTabs(activeRoute === 'dashboard' ? ['dashboard'] : ['dashboard', activeRoute]);
  }, [activeRoute]);

  const closeAllTabs = useCallback(() => {
    setOpenTabs(['dashboard']);
    setActiveRoute('dashboard');
  }, []);

  const notifySuccess = useCallback((message: string, traceId?: string) => {
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    setSuccessToast({ id, message, traceId });
  }, []);

  const dismissSuccess = useCallback(() => setSuccessToast(null), []);

  useEffect(() => {
    if (!successToast) return;
    const timer = window.setTimeout(() => {
      setSuccessToast((curr) => (curr?.id === successToast.id ? null : curr));
    }, 5000);
    return () => window.clearTimeout(timer);
  }, [successToast]);

  const dismissError = useCallback((id: string) => {
    setErrorQueue((prev) => prev.filter((e) => e.id !== id));
  }, []);

  const clearErrors = useCallback(() => setErrorQueue([]), []);

  const inspectTrace = useCallback(
    (traceId: string) => {
      setSelectedTraceId(traceId);
      navigate('traces');
    },
    [navigate]
  );

  const syncClientContext = useCallback(
    (tok: TokenPairResponse | null, overrideCtxToken?: string | null) => {
      const ctxToken = overrideCtxToken ?? tok?.signed_internal_context ?? null;
      apiClient.setContext({
        accessToken: tok?.access_token ?? null,
        refreshToken: tok?.refresh_token ?? null,
        signedInternalContext: ctxToken,
        userId: tok?.user_id ?? null,
        tenantId: tok?.effective_tenant_id ?? null,
        rootTenantId: tok?.root_tenant_id ?? null,
        dbShardKey: tok?.db_shard_key ?? null,
      });
    },
    []
  );

  const refreshTenants = useCallback(async () => {
    try {
      const res = await apiClient.get<TenantOut[]>('/iam-api/api/v1/tenants', {
        silentError: true,
        operationName: 'GET /api/v1/tenants',
        dedupe: false,
      });
      setAllTenants(res.data || []);
    } catch {
      // ignore
    }
  }, []);

  const refreshMenus = useCallback(async () => {
    try {
      const res = await apiClient.get<MenuOut[]>(
        `/iam-api/api/v1/menus/my-tree?_t=${Date.now()}`,
        {
          silentError: true,
          operationName: 'GET /api/v1/menus/my-tree',
          dedupe: false,
        }
      );
      if (Array.isArray(res.data)) {
        setAuthorizedMenus(res.data);
      }
    } catch {
      // fallback static menu handles display gracefully
    }
  }, []);

  const refreshActiveTab = useCallback(() => {
    setRefreshCounter((c) => c + 1);
    void refreshMenus();
    void refreshTenants();
  }, [refreshMenus, refreshTenants]);

  const refreshPendingHitlCount = useCallback(async () => {
    if (!apiClient.getContext().signedInternalContext) {
      setPendingHitlCount(0);
      return;
    }
    try {
      const res = await apiClient.get<{ items: HitlRequest[]; total: number }>(
        '/hazard-api/api/v1/mcp/hitl?status=PENDING_APPROVAL',
        { silentError: true, operationName: 'GET /api/v1/mcp/hitl (bell)' }
      );
      setPendingHitlCount(res.data.items?.length ?? res.data.total ?? 0);
    } catch {
      setPendingHitlCount(0);
    }
  }, []);

  const fetchSnapshotAndProfile = useCallback(
    async (tok: TokenPairResponse, targetTenantId?: string) => {
      syncClientContext(tok);
      const q = targetTenantId ? `?target_tenant_id=${encodeURIComponent(targetTenantId)}` : '';

      const [meRes, userRes, accRes, tenantsRes, menusRes] = await Promise.allSettled([
        apiClient.get<MeSnapshotResponse>(`/iam-api/api/v1/me/snapshot${q}`, {
          operationName: 'GET /api/v1/me/snapshot',
          silentError: true,
        }),
        apiClient.get<UserOut>(`/iam-api/api/v1/users/${encodeURIComponent(tok.user_id)}`, {
          operationName: 'GET /api/v1/users/{id}',
          silentError: true,
        }),
        apiClient.get<AccessibleTenantOut[]>('/iam-api/api/v1/auth/tenants', {
          operationName: 'GET /api/v1/auth/tenants',
          silentError: true,
        }),
        apiClient.get<TenantOut[]>('/iam-api/api/v1/tenants', {
          operationName: 'GET /api/v1/tenants',
          silentError: true,
        }),
        apiClient.get<MenuOut[]>('/iam-api/api/v1/menus/my-tree', {
          operationName: 'GET /api/v1/menus/my-tree',
          silentError: true,
        }),
      ]);

      if (meRes.status === 'fulfilled') {
        const body = meRes.value.data;
        const compiled = body.snapshot ?? (body as unknown as CompiledAuthzSnapshot);
        if (compiled && compiled.user_id) {
          setSnapshot(compiled);
        }
        const signed =
          body.internal_context_token ||
          body.signed_internal_context ||
          tok.signed_internal_context;
        setSignedInternalContext(signed);
        syncClientContext(tok, signed);
      } else {
        setSignedInternalContext(tok.signed_internal_context);
        syncClientContext(tok, tok.signed_internal_context);
      }

      if (userRes.status === 'fulfilled') setCurrentUser(userRes.value.data);
      if (accRes.status === 'fulfilled') setAccessibleTenants(accRes.value.data || []);
      if (tenantsRes.status === 'fulfilled') setAllTenants(tenantsRes.value.data || []);
      if (menusRes.status === 'fulfilled' && Array.isArray(menusRes.value.data)) {
        setAuthorizedMenus(menusRes.value.data);
      }

      await refreshPendingHitlCount();
    },
    [syncClientContext, refreshPendingHitlCount]
  );

  const login = useCallback(
    async (payload: LoginRequest) => {
      setAuthLoading(true);
      try {
        const res = await apiClient.post<TokenPairResponse>('/iam-api/api/v1/auth/login', payload, {
          operationName: 'POST /api/v1/auth/login',
        });
        const tok = res.data;
        setSession(tok);
        setAuthExpiredMessage(null);
        setSignedInternalContext(tok.signed_internal_context);
        try {
          sessionStorage.setItem(STORAGE_KEY, JSON.stringify({ tok }));
        } catch {
          // ignore
        }
        await fetchSnapshotAndProfile(tok);
        notifySuccess(`登录成功，欢迎回来 ${payload.username}`, res.traceId);
      } finally {
        setAuthLoading(false);
      }
    },
    [fetchSnapshotAndProfile, notifySuccess]
  );

  const switchTenant = useCallback(
    async (targetTenantId: string) => {
      if (!session) return;
      setAuthLoading(true);
      try {
        const res = await apiClient.post<TokenPairResponse>(
          '/iam-api/api/v1/auth/switch-tenant',
          { target_tenant_id: targetTenantId },
          { operationName: 'POST /api/v1/auth/switch-tenant' }
        );
        const tok = res.data;
        setSession(tok);
        setAuthExpiredMessage(null);
        setSignedInternalContext(tok.signed_internal_context);
        try {
          sessionStorage.setItem(STORAGE_KEY, JSON.stringify({ tok }));
        } catch {
          // ignore
        }
        await fetchSnapshotAndProfile(tok);
        const target = allTenants.find((t) => t.id === targetTenantId);
        notifySuccess(`已切换至单位视角：${target ? target.name : tok.effective_tenant_id}`, res.traceId);
      } finally {
        setAuthLoading(false);
      }
    },
    [session, allTenants, fetchSnapshotAndProfile, notifySuccess]
  );

  const refreshSnapshot = useCallback(
    async (targetTenantId?: string) => {
      if (!session) return;
      await fetchSnapshotAndProfile(session, targetTenantId);
    },
    [session, fetchSnapshotAndProfile]
  );

  const logout = useCallback(() => {
    setSession(null);
    setSnapshot(null);
    setSignedInternalContext(null);
    setCurrentUser(null);
    setAccessibleTenants([]);
    setAuthorizedMenus([]);
    setPendingHitlCount(0);
    setActiveRoute('dashboard');
    setOpenTabs(['dashboard']);
    syncClientContext(null);
    try {
      sessionStorage.removeItem(STORAGE_KEY);
      sessionStorage.removeItem(ROUTE_STORAGE_KEY);
      sessionStorage.removeItem(TABS_STORAGE_KEY);
      window.history.replaceState(null, '', '#/dashboard');
    } catch {
      // ignore
    }
  }, [syncClientContext]);

  // Register transparent 401 silent refresh & clean expiration fallback
  useEffect(() => {
    apiClient.setSessionHandlers({
      onRefresh: async () => {
        const refreshTok = apiClient.getContext().refreshToken;
        if (!refreshTok) return false;
        try {
          const res = await apiClient.post<TokenPairResponse>(
            '/iam-api/api/v1/auth/refresh',
            { refresh_token: refreshTok },
            { silentError: true, operationName: 'POST /api/v1/auth/refresh (silent)' }
          );
          const tok = res.data;
          setSession(tok);
          setSignedInternalContext(tok.signed_internal_context);
          syncClientContext(tok);
          try {
            sessionStorage.setItem(STORAGE_KEY, JSON.stringify({ tok }));
          } catch {
            // ignore
          }
          return true;
        } catch {
          return false;
        }
      },
      onAuthExpired: () => {
        setAuthExpiredMessage('登录状态已过期，请重新登录');
        logout();
      },
    });
    return () => {
      apiClient.setSessionHandlers({});
    };
  }, [syncClientContext, logout]);

  // Re-sync authorized menus when user returns to this tab (throttled to 15s)
  useEffect(() => {
    if (!session) return;
    let lastRefresh = Date.now();
    const onFocusOrVisible = () => {
      if (document.visibilityState !== 'visible') return;
      if (Date.now() - lastRefresh < 15_000) return;
      lastRefresh = Date.now();
      void refreshMenus();
    };
    window.addEventListener('focus', onFocusOrVisible);
    document.addEventListener('visibilitychange', onFocusOrVisible);
    return () => {
      window.removeEventListener('focus', onFocusOrVisible);
      document.removeEventListener('visibilitychange', onFocusOrVisible);
    };
  }, [session, refreshMenus]);

  // Restore active browser session if present; otherwise land cleanly on LoginPage (no auto-demo login!)
  useEffect(() => {
    let cancelled = false;
    const restore = async () => {
      try {
        const saved = sessionStorage.getItem(STORAGE_KEY);
        if (saved) {
          const parsed = JSON.parse(saved) as { tok?: TokenPairResponse };
          if (parsed.tok?.access_token) {
            if (!cancelled) {
              setSession(parsed.tok);
              setSignedInternalContext(parsed.tok.signed_internal_context);
            }
            await fetchSnapshotAndProfile(parsed.tok);
          }
        }
      } catch {
        // ignore invalid stored session
      }
    };
    void restore();
    return () => {
      cancelled = true;
    };
  }, [fetchSnapshotAndProfile]);

  const value = useMemo<AppContextValue>(
    () => ({
      activeRoute,
      activeTab: activeRoute,
      setActiveTab: navigate,
      openTabs,
      navigate,
      closeTab,
      closeOtherTabs,
      closeAllTabs,
      refreshCounter,
      refreshActiveTab,
      authorizedMenus,
      refreshMenus,
      selectedTraceId,
      setSelectedTraceId,
      inspectTrace,
      sidebarCollapsed,
      setSidebarCollapsed,
      settingsDrawerOpen,
      setSettingsDrawerOpen,
      themeSettings,
      updateThemeSettings,
      session,
      snapshot,
      signedInternalContext,
      currentUser,
      accessibleTenants,
      allTenants,
      authLoading,
      pendingHitlCount,
      refreshPendingHitlCount,
      login,
      switchTenant,
      refreshSnapshot,
      refreshTenants,
      logout,
      authExpiredMessage,
      clearAuthExpiredMessage: () => setAuthExpiredMessage(null),
      requestLogs,
      clearRequestLogs: () => apiClient.clearLogs(),
      errorQueue,
      dismissError,
      clearErrors,
      notifySuccess,
      successToast,
      dismissSuccess,
    }),
    [
      activeRoute,
      openTabs,
      navigate,
      closeTab,
      closeOtherTabs,
      closeAllTabs,
      refreshCounter,
      refreshActiveTab,
      authorizedMenus,
      refreshMenus,
      selectedTraceId,
      inspectTrace,
      sidebarCollapsed,
      settingsDrawerOpen,
      themeSettings,
      updateThemeSettings,
      session,
      snapshot,
      signedInternalContext,
      currentUser,
      accessibleTenants,
      allTenants,
      authLoading,
      pendingHitlCount,
      refreshPendingHitlCount,
      login,
      switchTenant,
      refreshSnapshot,
      refreshTenants,
      logout,
      authExpiredMessage,
      requestLogs,
      errorQueue,
      dismissError,
      clearErrors,
      notifySuccess,
      successToast,
      dismissSuccess,
    ]
  );

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
};

export function useApp(): AppContextValue {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error('useApp must be used inside AppProvider');
  return ctx;
}
