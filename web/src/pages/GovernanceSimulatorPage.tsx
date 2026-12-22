import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Activity,
  CheckCircle2,
  Info,
  Play,
  Plus,
  ShieldCheck,
  XCircle,
} from 'lucide-react';
import { ModalDialog } from '../components/ModalDialog';
import { Button } from '../components/ui/Button';
import { DataDenyModal, type DenySubjectType } from '../components/ui/DataDenyModal';
import { FileUploadWidget, type UploadedFileItem } from '../components/ui/FileUploadWidget';
import { MenuCheckboxTree } from '../components/ui/MenuCheckboxTree';
import { ProTable, type ProColumn } from '../components/ui/ProTable';
import { SearchCard } from '../components/ui/SearchCard';
import { SplitLayout } from '../components/ui/SplitLayout';
import { StatusTag } from '../components/ui/StatusTag';
import { TenantTree, buildIndentedTenantOptions } from '../components/ui/TenantTree';
import { useApp } from '../context/AppContext';
import { useDict } from '../context/DictContext';
import { apiClient } from '../lib/apiClient';
import type {
  DelegationOut,
  DepartmentOut,
  MenuOut,
  OffboardResponse,
  PermissionOut,
  PositionOut,
  RoleOut,
  SimulatePermissionResponse,
  SoDRuleOut,
  UserOut,
} from '../types/api';

const CERT_LABELS: Record<string, string> = {
  safety_officer: '高级审核资质',
  grid_inspector: '区域操作资质',
  electrician: '专业技术资质 A',
  high_altitude: '专项作业资质 B',
  hot_work: '专项作业资质 C',
  safety_engineer: '注册认证资质',
};

const DATA_SCOPE_OPTIONS = [
  { value: 'SELF', label: '仅本人' },
  { value: 'SELF_AND_PARTICIPANT', label: '本人及参与' },
  { value: 'DEPT', label: '本部门' },
  { value: 'DEPT_SUBTREE', label: '本部门及下级' },
  { value: 'SITE_GRID', label: '属地安全网格' },
  { value: 'TENANT', label: '本单位' },
  { value: 'TENANT_SUBTREE', label: '本单位及下属' },
  { value: 'CUSTOM', label: '自定义范围' },
];

const MASK_OPTIONS = [
  { value: 'READ_WRITE', label: '可读写' },
  { value: 'READ_ONLY', label: '只读' },
  { value: 'MASKED', label: '脱敏' },
  { value: 'HIDDEN', label: '隐藏' },
];

function isCertExpired(certVal: unknown): boolean {
  if (!certVal) return false;
  if (typeof certVal === 'string') {
    const dt = Date.parse(certVal);
    return !Number.isNaN(dt) && dt < Date.now();
  }
  if (typeof certVal === 'object' && certVal !== null) {
    const obj = certVal as Record<string, unknown>;
    const raw = obj.valid_until || obj.expires_at;
    if (typeof raw === 'string') {
      const dt = Date.parse(raw);
      return !Number.isNaN(dt) && dt < Date.now();
    }
    if (obj.valid === false) return true;
  }
  return false;
}

interface GovernanceSimulatorPageProps {
  mode?: 'users' | 'roles' | 'sod-delegations' | 'simulator';
}

export const GovernanceSimulatorPage: React.FC<GovernanceSimulatorPageProps> = ({
  mode = 'simulator',
}) => {
  const { allTenants, session, inspectTrace, notifySuccess, refreshMenus } = useApp();
  const { tDict } = useDict();

  const [users, setUsers] = useState<UserOut[]>([]);
  const [roles, setRoles] = useState<RoleOut[]>([]);
  const [positions, setPositions] = useState<PositionOut[]>([]);
  const [menusTree, setMenusTree] = useState<MenuOut[]>([]);
  const [permissions, setPermissions] = useState<PermissionOut[]>([]);
  const [sodRules, setSodRules] = useState<SoDRuleOut[]>([]);
  const [delegations, setDelegations] = useState<DelegationOut[]>([]);
  const [userFormDepts, setUserFormDepts] = useState<DepartmentOut[]>([]);
  const [loading, setLoading] = useState(false);

  // Filters
  const [keyword, setKeyword] = useState('');
  const [selectedTenantFilter, setSelectedTenantFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [sodSubTab, setSodSubTab] = useState<'sod' | 'delegations'>('sod');

  // --- User Modals ---
  const [userModalOpen, setUserModalOpen] = useState(false);
  const [editingUser, setEditingUser] = useState<UserOut | null>(null);
  const [uUsername, setUUsername] = useState('');
  const [uDisplayName, setUDisplayName] = useState('');
  const [uPassword, setUPassword] = useState('');
  const [uTenantId, setUTenantId] = useState('');
  const [uDeptId, setUDeptId] = useState('');
  const [uType, setUType] = useState<'INTERNAL' | 'CONTRACTOR'>('INTERNAL');
  const [uStatus, setUStatus] = useState<'ACTIVE' | 'DISABLED'>('ACTIVE');
  const [uPositionIds, setUPositionIds] = useState<string[]>([]);
  const [uRoleIds, setURoleIds] = useState<string[]>([]);
  const [savingUser, setSavingUser] = useState(false);

  const [resetPwdTarget, setResetPwdTarget] = useState<UserOut | null>(null);
  const [resetNewPwd, setResetNewPwd] = useState('');
  const [resettingPwd, setResettingPwd] = useState(false);

  const [assignRoleTarget, setAssignRoleTarget] = useState<UserOut | null>(null);
  const [assignRoleIds, setAssignRoleIds] = useState<string[]>([]);
  const [savingUserRoles, setSavingUserRoles] = useState(false);

  const [assignPosTarget, setAssignPosTarget] = useState<UserOut | null>(null);
  const [assignPosIds, setAssignPosIds] = useState<string[]>([]);
  const [savingUserPos, setSavingUserPos] = useState(false);

  const [certTarget, setCertTarget] = useState<UserOut | null>(null);
  const [certKey, setCertKey] = useState('safety_officer');
  const [certValidUntil, setCertValidUntil] = useState('2028-12-31');
  const [savingCert, setSavingCert] = useState(false);

  // Offboarding Modal
  const [offboardTarget, setOffboardTarget] = useState<UserOut | null>(null);
  const [offboardReason, setOffboardReason] = useState('员工离职 - 一键触发零信任秒级吊销');
  const [offboarding, setOffboarding] = useState(false);
  const [lastOffboard, setLastOffboard] = useState<{
    data: OffboardResponse;
    traceId: string;
    username: string;
  } | null>(null);

  // --- Role Modals ---
  const [roleModalOpen, setRoleModalOpen] = useState(false);
  const [editingRole, setEditingRole] = useState<RoleOut | null>(null);
  const [rTenantId, setRTenantId] = useState('');
  const [rCode, setRCode] = useState('');
  const [rName, setRName] = useState('');
  const [rDesc, setRDesc] = useState('');
  const [rScopeType, setRScopeType] = useState('TENANT');
  const [rMaskCost, setRMaskCost] = useState('READ_WRITE');
  const [rMaskReporter, setRMaskReporter] = useState('READ_WRITE');
  const [rMenuIds, setRMenuIds] = useState<string[]>([]);
  const [savingRole, setSavingRole] = useState(false);

  const [roleMenusTarget, setRoleMenusTarget] = useState<RoleOut | null>(null);
  const [roleMenusChecked, setRoleMenusChecked] = useState<string[]>([]);
  const [savingRoleMenus, setSavingRoleMenus] = useState(false);
  const [denyTarget, setDenyTarget] = useState<{
    subjectType: DenySubjectType;
    subjectId: string;
    subjectName: string;
    tenantId: string;
  } | null>(null);
  const [userAttTarget, setUserAttTarget] = useState<UserOut | null>(null);
  const [userAttList, setUserAttList] = useState<UploadedFileItem[]>([]);

  // --- What-If Simulator ---
  const [simUserId, setSimUserId] = useState('');
  const [simTenantId, setSimTenantId] = useState('');
  const [simPermCode, setSimPermCode] = useState('ehs:hazard:close');
  const [simRiskLevel, setSimRiskLevel] = useState('3');
  const [simRequiredCert, setSimRequiredCert] = useState('safety_officer');
  const [simRunning, setSimRunning] = useState(false);
  const [simResult, setSimResult] = useState<{
    data: SimulatePermissionResponse;
    traceId: string;
  } | null>(null);

  const loadGovernanceData = useCallback(async () => {
    setLoading(true);
    try {
      const rootTenantId =
        session?.root_tenant_id || allTenants.find((t) => t.tenant_type === 'GROUP')?.id;

      const [usersRes, rolesRes, posRes, menuRes, permsRes, sodRes, delRes] =
        await Promise.allSettled([
          apiClient.get<UserOut[]>('/iam-api/api/v1/users', {
            silentError: true,
            operationName: 'GET /api/v1/users',
            dedupe: false,
          }),
          apiClient.get<RoleOut[]>('/iam-api/api/v1/roles', {
            silentError: true,
            operationName: 'GET /api/v1/roles',
            dedupe: false,
          }),
          apiClient.get<PositionOut[]>('/iam-api/api/v1/positions', {
            silentError: true,
            operationName: 'GET /api/v1/positions',
            dedupe: false,
          }),
          apiClient.get<MenuOut[]>('/iam-api/api/v1/menus?tree=true', {
            silentError: true,
            operationName: 'GET /api/v1/menus?tree=true',
            dedupe: false,
          }),
          apiClient.get<PermissionOut[]>('/iam-api/api/v1/permissions', {
            silentError: true,
            operationName: 'GET /api/v1/permissions',
          }),
          rootTenantId
            ? apiClient.get<SoDRuleOut[]>(
                `/iam-api/api/v1/governance/sod-rules?root_tenant_id=${encodeURIComponent(rootTenantId)}`,
                { silentError: true, operationName: 'GET /api/v1/governance/sod-rules' }
              )
            : Promise.resolve({ data: [] as SoDRuleOut[] }),
          apiClient.get<DelegationOut[]>('/iam-api/api/v1/governance/delegations', {
            silentError: true,
            operationName: 'GET /api/v1/governance/delegations',
          }),
        ]);

      if (usersRes.status === 'fulfilled') setUsers(usersRes.value.data);
      if (rolesRes.status === 'fulfilled') setRoles(rolesRes.value.data);
      if (posRes.status === 'fulfilled') setPositions(posRes.value.data);
      if (menuRes.status === 'fulfilled') setMenusTree(menuRes.value.data || []);
      if (permsRes.status === 'fulfilled') setPermissions(permsRes.value.data);
      if (sodRes.status === 'fulfilled') setSodRules(sodRes.value.data);
      if (delRes.status === 'fulfilled') setDelegations(delRes.value.data);
    } finally {
      setLoading(false);
    }
  }, [session?.root_tenant_id, allTenants]);

  useEffect(() => {
    void loadGovernanceData();
  }, [loadGovernanceData]);

  // Load departments when user modal tenant changes
  useEffect(() => {
    if (!userModalOpen || !uTenantId) {
      setUserFormDepts([]);
      return;
    }
    const controller = new AbortController();
    void apiClient
      .get<DepartmentOut[]>(
        `/iam-api/api/v1/departments?tenant_id=${encodeURIComponent(uTenantId)}`,
        { silentError: true, signal: controller.signal }
      )
      .then((res) => setUserFormDepts(res.data || []))
      .catch(() => setUserFormDepts([]));
    return () => controller.abort();
  }, [userModalOpen, uTenantId]);

  useEffect(() => {
    if (!simUserId && users.length > 0) setSimUserId(session?.user_id || users[0].id);
    if (!simTenantId && allTenants.length > 0) {
      setSimTenantId(session?.effective_tenant_id || allTenants[0].id);
    }
  }, [users, allTenants, simUserId, simTenantId, session]);

  const tenantMap = useMemo(() => {
    const m = new Map<string, string>();
    for (const t of allTenants) m.set(t.id, t.name);
    return m;
  }, [allTenants]);

  const indentedTenantOptions = useMemo(() => buildIndentedTenantOptions(allTenants), [allTenants]);

  const userCountsByTenant = useMemo(() => {
    const m = new Map<string, number>();
    for (const u of users) {
      m.set(u.tenant_id, (m.get(u.tenant_id) || 0) + 1);
    }
    return m;
  }, [users]);

  const userMap = useMemo(() => {
    const m = new Map<string, string>();
    for (const u of users) m.set(u.id, `${u.display_name} (${u.username})`);
    return m;
  }, [users]);

  const filteredUsers = useMemo(() => {
    return users.filter((u) => {
      if (selectedTenantFilter && u.tenant_id !== selectedTenantFilter) return false;
      if (statusFilter && u.status !== statusFilter) return false;
      if (keyword.trim()) {
        const q = keyword.trim().toLowerCase();
        if (!u.display_name.toLowerCase().includes(q) && !u.username.toLowerCase().includes(q)) {
          return false;
        }
      }
      return true;
    });
  }, [users, selectedTenantFilter, statusFilter, keyword]);

  const filteredRoles = useMemo(() => {
    const q = keyword.trim().toLowerCase();
    if (!q) return roles;
    return roles.filter(
      (r) =>
        r.name.toLowerCase().includes(q) ||
        r.code.toLowerCase().includes(q) ||
        r.description.toLowerCase().includes(q)
    );
  }, [roles, keyword]);

  // --- User Actions ---
  const openCreateUser = useCallback(() => {
    setEditingUser(null);
    setUUsername('');
    setUDisplayName('');
    setUPassword('Demo@123456');
    setUTenantId(selectedTenantFilter || session?.effective_tenant_id || allTenants[0]?.id || '');
    setUDeptId('');
    setUType('INTERNAL');
    setUStatus('ACTIVE');
    setUPositionIds([]);
    setURoleIds([]);
    setUserModalOpen(true);
  }, [selectedTenantFilter, session?.effective_tenant_id, allTenants]);

  const openEditUser = useCallback((u: UserOut) => {
    setEditingUser(u);
    setUUsername(u.username);
    setUDisplayName(u.display_name);
    setUPassword('');
    setUTenantId(u.tenant_id);
    setUDeptId(u.dept_id || '');
    setUType(u.user_type === 'CONTRACTOR' ? 'CONTRACTOR' : 'INTERNAL');
    setUStatus(u.status === 'ACTIVE' ? 'ACTIVE' : 'DISABLED');
    setUPositionIds(u.position_ids || []);
    setURoleIds(u.role_ids || []);
    setUserModalOpen(true);
  }, []);

  const handleSaveUser = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingUser(true);
    try {
      if (editingUser) {
        const res = await apiClient.put<UserOut>(
          `/iam-api/api/v1/users/${encodeURIComponent(editingUser.id)}`,
          {
            display_name: uDisplayName.trim(),
            tenant_id: uTenantId,
            dept_id: uDeptId || null,
            user_type: uType,
            status: uStatus,
            position_ids: uPositionIds,
          },
          { operationName: 'PUT /api/v1/users/{id}' }
        );
        notifySuccess(`已更新用户「${res.data.display_name}」`, res.traceId);
      } else {
        const res = await apiClient.post<UserOut>(
          '/iam-api/api/v1/users',
          {
            username: uUsername.trim(),
            display_name: uDisplayName.trim(),
            password: uPassword,
            tenant_id: uTenantId,
            dept_id: uDeptId || null,
            user_type: uType,
            safety_exam_passed: true,
          },
          { operationName: 'POST /api/v1/users' }
        );
        if (uPositionIds.length > 0) {
          await apiClient.put(
            `/iam-api/api/v1/users/${encodeURIComponent(res.data.id)}/positions`,
            { position_ids: uPositionIds },
            { silentError: true }
          );
        }
        if (uRoleIds.length > 0) {
          await apiClient.put(
            `/iam-api/api/v1/users/${encodeURIComponent(res.data.id)}/roles`,
            { role_ids: uRoleIds },
            { silentError: true }
          );
        }
        notifySuccess(`已新增用户「${res.data.display_name}」`, res.traceId);
      }
      setUserModalOpen(false);
      await loadGovernanceData();
    } catch {
      // handled globally
    } finally {
      setSavingUser(false);
    }
  };

  const handleResetPassword = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!resetPwdTarget) return;
    setResettingPwd(true);
    try {
      const res = await apiClient.post(
        `/iam-api/api/v1/users/${encodeURIComponent(resetPwdTarget.id)}/reset-password`,
        { new_password: resetNewPwd },
        { operationName: 'POST /api/v1/users/{id}/reset-password' }
      );
      setResetPwdTarget(null);
      setResetNewPwd('');
      notifySuccess(`已重置「${resetPwdTarget.display_name}」的登录密码`, res.traceId);
    } catch {
      // handled globally
    } finally {
      setResettingPwd(false);
    }
  };

  const handleSaveUserRoles = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!assignRoleTarget) return;
    setSavingUserRoles(true);
    try {
      const res = await apiClient.put(
        `/iam-api/api/v1/users/${encodeURIComponent(assignRoleTarget.id)}/roles`,
        { role_ids: assignRoleIds },
        { operationName: 'PUT /api/v1/users/{id}/roles' }
      );
      setAssignRoleTarget(null);
      notifySuccess(`已更新「${assignRoleTarget.display_name}」的角色分配`, res.traceId);
      await loadGovernanceData();
    } catch {
      // handled globally
    } finally {
      setSavingUserRoles(false);
    }
  };

  const handleSaveUserPositions = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!assignPosTarget) return;
    setSavingUserPos(true);
    try {
      const res = await apiClient.put(
        `/iam-api/api/v1/users/${encodeURIComponent(assignPosTarget.id)}/positions`,
        { position_ids: assignPosIds },
        { operationName: 'PUT /api/v1/users/{id}/positions' }
      );
      setAssignPosTarget(null);
      notifySuccess(`已更新「${assignPosTarget.display_name}」的岗位信息`, res.traceId);
      await loadGovernanceData();
    } catch {
      // handled globally
    } finally {
      setSavingUserPos(false);
    }
  };

  const handleSaveCert = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!certTarget) return;
    setSavingCert(true);
    try {
      const res = await apiClient.put(
        `/iam-api/api/v1/users/${encodeURIComponent(certTarget.id)}/certs`,
        {
          abac_certs: {
            [certKey]: {
              valid: true,
              valid_until: `${certValidUntil}T23:59:59Z`,
            },
          },
          merge: true,
        },
        { operationName: 'PUT /api/v1/users/{id}/certs' }
      );
      setCertTarget(null);
      notifySuccess(`已更新「${certTarget.display_name}」的特种资质`, res.traceId);
      await loadGovernanceData();
    } catch {
      // handled globally
    } finally {
      setSavingCert(false);
    }
  };

  const handleConfirmOffboard = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!offboardTarget) return;
    setOffboarding(true);
    try {
      const res = await apiClient.post<OffboardResponse>(
        `/iam-api/api/v1/governance/users/${encodeURIComponent(offboardTarget.id)}/offboard`,
        { reason: offboardReason },
        { operationName: 'POST /api/v1/governance/users/{id}/offboard' }
      );
      setLastOffboard({
        data: res.data,
        traceId: res.traceId,
        username: offboardTarget.display_name,
      });
      setOffboardTarget(null);
      notifySuccess(`已完成「${offboardTarget.display_name}」一键离职吊销`, res.traceId);
      await loadGovernanceData();
    } catch {
      // handled globally
    } finally {
      setOffboarding(false);
    }
  };

  // --- Role Actions ---
  const openCreateRole = useCallback(() => {
    setEditingRole(null);
    setRTenantId(session?.effective_tenant_id || allTenants[0]?.id || '');
    setRCode(`role_${Math.floor(100 + Math.random() * 899)}`);
    setRName('');
    setRDesc('');
    setRScopeType('TENANT');
    setRMaskCost('READ_WRITE');
    setRMaskReporter('READ_WRITE');
    setRMenuIds([]);
    setRoleModalOpen(true);
  }, [session?.effective_tenant_id, allTenants]);

  const openEditRole = useCallback((r: RoleOut) => {
    setEditingRole(r);
    setRTenantId(r.tenant_id);
    setRCode(r.code);
    setRName(r.name);
    setRDesc(r.description || '');
    setRScopeType(r.data_scopes?.[0]?.scope_type || 'TENANT');
    const policy = (r.field_mask_policy || {}) as Record<string, unknown>;
    const hazardPolicy =
      policy.hazard && typeof policy.hazard === 'object'
        ? (policy.hazard as Record<string, string>)
        : (policy as Record<string, string>);
    setRMaskCost(typeof hazardPolicy.estimated_cost === 'string' ? hazardPolicy.estimated_cost : 'READ_WRITE');
    setRMaskReporter(
      typeof hazardPolicy.reporter_real_name === 'string'
        ? hazardPolicy.reporter_real_name
        : 'READ_WRITE'
    );
    setRMenuIds(r.menu_ids || []);
    setRoleModalOpen(true);
  }, []);

  const handleSaveRole = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingRole(true);
    try {
      const fieldPolicy: Record<string, string> = {};
      if (rMaskCost !== 'READ_WRITE') fieldPolicy.estimated_cost = rMaskCost;
      if (rMaskReporter !== 'READ_WRITE') fieldPolicy.reporter_real_name = rMaskReporter;

      const dataScopes = [
        {
          module_key: 'hazard',
          scope_type: rScopeType,
          custom_tenant_ids: [],
          custom_dept_ids: [],
          custom_site_ids: [],
        },
      ];

      if (editingRole) {
        const res = await apiClient.put<RoleOut>(
          `/iam-api/api/v1/roles/${encodeURIComponent(editingRole.id)}`,
          {
            name: rName.trim(),
            description: rDesc.trim(),
            data_scopes: dataScopes,
            field_mask_policy: fieldPolicy,
          },
          { operationName: 'PUT /api/v1/roles/{id}' }
        );
        await apiClient.put(
          `/iam-api/api/v1/roles/${encodeURIComponent(editingRole.id)}/menus`,
          { menu_ids: rMenuIds },
          { silentError: true }
        );
        notifySuccess(`已更新角色「${res.data.name}」`, res.traceId);
      } else {
        const res = await apiClient.post<RoleOut>(
          '/iam-api/api/v1/roles',
          {
            tenant_id: rTenantId,
            code: rCode.trim(),
            name: rName.trim(),
            description: rDesc.trim(),
            permission_codes: [],
            data_scopes: dataScopes,
            field_mask_policy: fieldPolicy,
          },
          { operationName: 'POST /api/v1/roles' }
        );
        if (rMenuIds.length > 0) {
          await apiClient.put(
            `/iam-api/api/v1/roles/${encodeURIComponent(res.data.id)}/menus`,
            { menu_ids: rMenuIds },
            { silentError: true }
          );
        }
        notifySuccess(`已新增角色「${res.data.name}」`, res.traceId);
      }
      setRoleModalOpen(false);
      await loadGovernanceData();
      await refreshMenus();
    } catch {
      // handled globally
    } finally {
      setSavingRole(false);
    }
  };

  const openRoleMenusModal = useCallback(async (r: RoleOut) => {
    setRoleMenusTarget(r);
    setRoleMenusChecked(r.menu_ids || []);
    try {
      const res = await apiClient.get<{ menu_ids?: string[] } | string[]>(
        `/iam-api/api/v1/roles/${encodeURIComponent(r.id)}/menus`,
        { silentError: true }
      );
      if (Array.isArray(res.data)) setRoleMenusChecked(res.data);
      else if (Array.isArray(res.data?.menu_ids)) setRoleMenusChecked(res.data.menu_ids);
    } catch {
      // keep fallback
    }
  }, []);

  const handleSaveRoleMenus = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!roleMenusTarget) return;
    setSavingRoleMenus(true);
    try {
      const res = await apiClient.put(
        `/iam-api/api/v1/roles/${encodeURIComponent(roleMenusTarget.id)}/menus`,
        { menu_ids: roleMenusChecked },
        { operationName: 'PUT /api/v1/roles/{id}/menus' }
      );
      setRoleMenusTarget(null);
      notifySuccess(`已保存「${roleMenusTarget.name}」的菜单与按钮权限`, res.traceId);
      await loadGovernanceData();
      await refreshMenus();
    } catch {
      // handled globally
    } finally {
      setSavingRoleMenus(false);
    }
  };

  const handleDeleteRole = useCallback(
    async (r: RoleOut) => {
      if (!window.confirm(`确定删除角色「${r.name}」吗？`)) return;
      try {
        const res = await apiClient.delete(`/iam-api/api/v1/roles/${encodeURIComponent(r.id)}`, {
          operationName: 'DELETE /api/v1/roles/{id}',
        });
        notifySuccess(`已删除角色「${r.name}」`, res.traceId);
        await loadGovernanceData();
      } catch {
        // handled globally
      }
    },
    [notifySuccess, loadGovernanceData]
  );

  const handleRevokeDelegation = useCallback(
    async (delegationId: string) => {
      try {
        const res = await apiClient.delete<DelegationOut>(
          `/iam-api/api/v1/governance/delegations/${encodeURIComponent(delegationId)}`,
          { operationName: 'DELETE /api/v1/governance/delegations/{id}' }
        );
        notifySuccess('已撤销临时代理授权', res.traceId);
        await loadGovernanceData();
      } catch {
        // handled globally
      }
    },
    [notifySuccess, loadGovernanceData]
  );

  const handleRunSimulation = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!simUserId || !simTenantId || !simPermCode) return;
    setSimRunning(true);
    try {
      const resourceAttrs: Record<string, unknown> = {};
      if (simRiskLevel) resourceAttrs.risk_level = Number(simRiskLevel);
      const res = await apiClient.post<SimulatePermissionResponse>(
        '/iam-api/api/v1/simulator/evaluate',
        {
          user_id: simUserId,
          target_tenant_id: simTenantId,
          perm_code: simPermCode,
          module_key: 'hazard',
          resource_attrs: resourceAttrs,
          required_cert_key: simRequiredCert.trim() || null,
        },
        { operationName: 'POST /api/v1/simulator/evaluate' }
      );
      setSimResult({ data: res.data, traceId: res.traceId });
    } catch {
      // handled globally
    } finally {
      setSimRunning(false);
    }
  };

  // --- Columns ---
  const userColumns: ProColumn<UserOut>[] = useMemo(
    () => [
      {
        key: 'user',
        title: '姓名 / 账号',
        width: '140px',
        render: (u) => (
          <div>
            <div className="flex items-center gap-1.5 font-medium text-black/88">
              <span>{u.display_name}</span>
              {u.is_super_admin && <StatusTag tone="purple">超管</StatusTag>}
            </div>
            <div className="font-mono text-[11.5px] text-black/45">{u.username}</div>
          </div>
        ),
        csvValue: (u) => `${u.display_name} (${u.username})`,
      },
      {
        key: 'tenant',
        title: '所属单位',
        width: '120px',
        render: (u) => (
          <span className="text-[12.5px] text-black/75">
            {tenantMap.get(u.tenant_id) || '-'}
          </span>
        ),
        csvValue: (u) => tenantMap.get(u.tenant_id) || u.tenant_id,
      },
      {
        key: 'roles',
        title: '角色',
        width: '130px',
        render: (u) =>
          u.role_names && u.role_names.length > 0 ? (
            <div className="flex flex-wrap gap-1">
              {u.role_names.map((rn) => (
                <StatusTag key={rn} tone="blue">
                  {rn}
                </StatusTag>
              ))}
            </div>
          ) : (
            <span className="text-[12px] text-black/35">-</span>
          ),
        csvValue: (u) => (u.role_names || []).join('、'),
      },
      {
        key: 'positions',
        title: '岗位',
        width: '115px',
        render: (u) =>
          u.position_names && u.position_names.length > 0 ? (
            <div className="flex flex-wrap gap-1">
              {u.position_names.map((pn) => (
                <StatusTag key={pn} tone="cyan">
                  {pn}
                </StatusTag>
              ))}
            </div>
          ) : (
            <span className="text-[12px] text-black/35">-</span>
          ),
        csvValue: (u) => (u.position_names || []).join('、'),
      },
      {
        key: 'type',
        title: '身份 / 状态',
        width: '145px',
        render: (u) => {
          const ut = tDict('user_type', u.user_type, u.user_type_label);
          const st = tDict('status', u.status, u.status_label);
          return (
            <div className="flex flex-wrap gap-1">
              <StatusTag tone={ut.tone}>{ut.label}</StatusTag>
              <StatusTag tone={st.tone} dot>
                {st.label}
              </StatusTag>
            </div>
          );
        },
        csvValue: (u) => `${u.user_type_label || u.user_type}/${u.status_label || u.status}`,
      },
      {
        key: 'certs',
        title: '扩展资质属性',
        render: (u) => {
          const entries = Object.entries(u.abac_certs || {});
          if (entries.length === 0) {
            return <span className="text-[12px] text-black/35">无</span>;
          }
          return (
            <div className="flex flex-wrap gap-1">
              {entries.map(([k, v]) => {
                const expired = isCertExpired(v);
                const label = CERT_LABELS[k] || k;
                return (
                  <span key={k} title={k}>
                    <StatusTag tone={expired ? 'red' : 'green'}>
                      {label}: {expired ? '已过期' : '有效'}
                    </StatusTag>
                  </span>
                );
              })}
            </div>
          );
        },
        csvValue: (u) =>
          Object.entries(u.abac_certs || {})
            .map(([k, v]) => `${CERT_LABELS[k] || k}:${isCertExpired(v) ? '已过期' : '有效'}`)
            .join('、'),
      },
      {
        key: 'actions',
        title: '操作',
        width: '240px',
        align: 'right',
        render: (u) => (
          <div className="flex min-w-[200px] flex-wrap items-center justify-end gap-x-2.5 gap-y-1 text-[12px]">
            <button
              type="button"
              onClick={() => openEditUser(u)}
              className="brand-text whitespace-nowrap hover:underline"
            >
              编辑
            </button>
            <button
              type="button"
              onClick={() => {
                setResetPwdTarget(u);
                setResetNewPwd('');
              }}
              className="whitespace-nowrap text-[#d46b08] hover:underline"
            >
              重置密码
            </button>
            <button
              type="button"
              onClick={() => {
                setAssignRoleTarget(u);
                setAssignRoleIds(u.role_ids || []);
              }}
              className="whitespace-nowrap text-[#722ed1] hover:underline"
            >
              分配角色
            </button>
            <button
              type="button"
              onClick={() => {
                setAssignPosTarget(u);
                setAssignPosIds(u.position_ids || []);
              }}
              className="whitespace-nowrap text-[#08979c] hover:underline"
            >
              分配岗位
            </button>
            <button
              type="button"
              onClick={() => {
                setCertTarget(u);
                setCertKey('safety_officer');
                setCertValidUntil('2028-12-31');
              }}
              className="whitespace-nowrap text-[#389e0d] hover:underline"
            >
              扩展资质
            </button>
            <Button
              variant="link"
              size="xs"
              onClick={() => {
                setUserAttTarget(u);
                setUserAttList([]);
                void apiClient
                  .get<UploadedFileItem[]>(
                    `/iam-api/api/v1/files?biz_type=USER_ATTACHMENT&biz_id=${encodeURIComponent(u.id)}`
                  )
                  .then((res) => setUserAttList(res.data))
                  .catch(() => setUserAttList([]));
              }}
            >
              附件
            </Button>
            <Button
              variant="link-warning"
              size="xs"
              onClick={() =>
                setDenyTarget({
                  subjectType: 'USER',
                  subjectId: u.id,
                  subjectName: u.display_name,
                  tenantId: u.tenant_id,
                })
              }
            >
              数据限制
            </Button>
            <Button
              variant="link-danger"
              size="xs"
              disabled={u.status !== 'ACTIVE' || u.is_super_admin}
              onClick={() => setOffboardTarget(u)}
            >
              一键离职
            </Button>
          </div>
        ),
      },
    ],
    [tenantMap, tDict, openEditUser]
  );

  const roleColumns: ProColumn<RoleOut>[] = useMemo(
    () => [
      {
        key: 'name',
        title: '角色名称 / 编码',
        render: (r) => (
          <div>
            <div className="flex items-center gap-1.5 font-medium text-black/88">
              <span>{r.name}</span>
              {r.is_template && <StatusTag tone="purple">集团模板</StatusTag>}
              {r.is_system && <StatusTag tone="default">系统内置</StatusTag>}
            </div>
            <div className="font-mono text-[11.5px] text-black/45">
              {r.code} · {tenantMap.get(r.tenant_id) || '-'}
            </div>
          </div>
        ),
        csvValue: (r) => `${r.name} (${r.code})`,
      },
      {
        key: 'scopes',
        title: '数据可见范围',
        render: (r) => (
          <div className="flex flex-wrap gap-1">
            {r.data_scopes.length === 0 ? (
              <StatusTag>仅本人</StatusTag>
            ) : (
              r.data_scopes.map((ds, i) => {
                const sc = tDict('data_scope', ds.scope_type);
                return (
                  <StatusTag key={i} tone={sc.tone}>
                    {sc.label}
                  </StatusTag>
                );
              })
            )}
          </div>
        ),
        csvValue: (r) => r.data_scopes.map((s) => tDict('data_scope', s.scope_type).label).join('、'),
      },
      {
        key: 'mask',
        title: '敏感字段脱敏策略',
        render: (r) => {
          const policy = (r.field_mask_policy || {}) as Record<string, unknown>;
          const entries = Object.entries(policy);
          if (entries.length === 0) return <span className="text-[12px] text-black/35">无脱敏</span>;
          return (
            <div className="flex flex-wrap gap-1">
              {entries.map(([k, v]) => {
                const vis =
                  typeof v === 'string'
                    ? tDict('field_visibility', v)
                    : { label: '已配置', tone: 'gold' as const };
                const fieldCn =
                  k === 'estimated_cost'
                    ? '预估费用'
                    : k === 'reporter_real_name'
                      ? '上报人实名'
                      : k;
                return (
                  <StatusTag key={k} tone={vis.tone}>
                    {fieldCn}: {vis.label}
                  </StatusTag>
                );
              })}
            </div>
          );
        },
        csvValue: (r) => JSON.stringify(r.field_mask_policy || {}),
      },
      {
        key: 'menus',
        title: '已绑菜单 / 权限点',
        width: '135px',
        align: 'center',
        render: (r) => (
          <div className="inline-flex gap-1">
            <StatusTag tone="purple">{(r.menu_ids || []).length} 菜单</StatusTag>
            <StatusTag tone="cyan">{r.permission_codes.length} 权限</StatusTag>
          </div>
        ),
        csvValue: (r) => `${(r.menu_ids || []).length} / ${r.permission_codes.length}`,
      },
      {
        key: 'actions',
        title: '操作',
        width: '195px',
        align: 'right',
        render: (r) => (
          <div className="inline-flex items-center gap-2 text-[12.5px] whitespace-nowrap">
            <button
              type="button"
              onClick={() => openEditRole(r)}
              className="brand-text hover:underline"
            >
              编辑
            </button>
            <span className="text-black/15">|</span>
            <button
              type="button"
              onClick={() => void openRoleMenusModal(r)}
              className="text-[#722ed1] hover:underline"
            >
              分配菜单权限
            </button>
            <span className="text-black/15">|</span>
            <Button
              variant="link-warning"
              size="xs"
              onClick={() =>
                setDenyTarget({
                  subjectType: 'ROLE',
                  subjectId: r.id,
                  subjectName: r.name,
                  tenantId: r.tenant_id,
                })
              }
            >
              数据限制
            </Button>
            <span className="text-black/15">|</span>
            <Button
              variant="link-danger"
              size="xs"
              disabled={r.is_system}
              title={r.is_system ? '系统内置角色不可删除' : '删除角色'}
              onClick={() => void handleDeleteRole(r)}
            >
              删除
            </Button>
          </div>
        ),
      },
    ],
    [tenantMap, tDict, openEditRole, openRoleMenusModal, handleDeleteRole]
  );

  const sodColumns: ProColumn<SoDRuleOut>[] = useMemo(
    () => [
      {
        key: 'name',
        title: '规则名称 / 编码',
        render: (r) => (
          <div>
            <div className="font-medium text-black/88">{r.name}</div>
            <div className="font-mono text-[11.5px] text-black/45">{r.code}</div>
          </div>
        ),
        csvValue: (r) => `${r.name} (${r.code})`,
      },
      {
        key: 'type',
        title: '规则类型',
        width: '140px',
        render: (r) => {
          const rt = tDict('sod_rule_type', r.rule_type);
          return <StatusTag tone={rt.tone}>{rt.label}</StatusTag>;
        },
        csvValue: (r) => r.rule_type,
      },
      {
        key: 'conflicts',
        title: '互斥动作 / 角色集合',
        render: (r) => (
          <div className="flex flex-wrap gap-1">
            {r.conflict_items.map((item) => (
              <StatusTag key={item} tone="red" mono>
                {item}
              </StatusTag>
            ))}
          </div>
        ),
        csvValue: (r) => r.conflict_items.join(' <-> '),
      },
      {
        key: 'mode',
        title: '执行策略',
        width: '110px',
        render: (r) => {
          const em = tDict('enforcement_mode', r.enforcement_mode);
          return (
            <StatusTag tone={em.tone} dot>
              {em.label}
            </StatusTag>
          );
        },
        csvValue: (r) => r.enforcement_mode,
      },
    ],
    [tDict]
  );

  const delegationColumns: ProColumn<DelegationOut>[] = useMemo(
    () => [
      {
        key: 'pair',
        title: '委托人 → 受托人',
        render: (d) => (
          <span className="font-medium text-black/85">
            {userMap.get(d.delegator_id) || d.delegator_id.slice(0, 8)} →{' '}
            {userMap.get(d.delegatee_id) || d.delegatee_id.slice(0, 8)}
          </span>
        ),
        csvValue: (d) => `${d.delegator_id} -> ${d.delegatee_id}`,
      },
      {
        key: 'modules',
        title: '授权模块',
        render: (d) => <StatusTag mono>{d.scope_modules.join(', ')}</StatusTag>,
        csvValue: (d) => d.scope_modules.join(','),
      },
      {
        key: 'window',
        title: '有效期',
        render: (d) => (
          <span className="font-mono text-[12px] text-black/65">
            {new Date(d.valid_from).toLocaleDateString()} ~{' '}
            {new Date(d.valid_until).toLocaleDateString()}
          </span>
        ),
      },
      {
        key: 'status',
        title: '状态',
        width: '100px',
        render: (d) => {
          const st = tDict('status', d.status);
          return (
            <StatusTag tone={st.tone} dot>
              {st.label}
            </StatusTag>
          );
        },
      },
      {
        key: 'actions',
        title: '操作',
        width: '100px',
        align: 'right',
        render: (d) =>
          d.status === 'ACTIVE' ? (
            <button
              type="button"
              onClick={() => void handleRevokeDelegation(d.id)}
              className="text-[12.5px] font-medium text-[#cf1322] hover:underline"
            >
              立即撤销
            </button>
          ) : (
            <span className="text-[12px] text-black/35">-</span>
          ),
      },
    ],
    [userMap, handleRevokeDelegation, tDict]
  );

  // MODE 1: Users & Certifications (SplitLayout: Hierarchical TenantTree + Right ProTable)
  if (mode === 'users') {
    return (
      <>
        <SplitLayout
          left={
            <TenantTree
              tenants={allTenants}
              selectedId={selectedTenantFilter}
              onSelect={setSelectedTenantFilter}
              title="按单位筛选用户"
              showAllOption
              allLabel="全部单位用户"
              allCount={users.length}
              counts={userCountsByTenant}
              sessionRootTenantId={session?.root_tenant_id ?? null}
            />
          }
          right={
            <>
              <SearchCard
                onSearch={() => void loadGovernanceData()}
                onReset={() => {
                  setKeyword('');
                  setStatusFilter('');
                  setSelectedTenantFilter('');
                }}
              >
                <div className="flex items-center gap-2">
                  <label className="text-[13px] text-black/75" htmlFor="u-kw">
                    用户姓名/账号:
                  </label>
                  <input
                    id="u-kw"
                    value={keyword}
                    onChange={(e) => setKeyword(e.target.value)}
                    placeholder="搜索姓名或用户名"
                    className="ant-input h-8 w-44 px-2.5 text-[13px]"
                  />
                </div>
                <div className="flex items-center gap-2">
                  <label className="text-[13px] text-black/75" htmlFor="u-st">
                    状态:
                  </label>
                  <select
                    id="u-st"
                    value={statusFilter}
                    onChange={(e) => setStatusFilter(e.target.value)}
                    className="ant-input h-8 w-32 px-2 text-[13px]"
                  >
                    <option value="">全部</option>
                    <option value="ACTIVE">在职</option>
                    <option value="DISABLED">已离职/停用</option>
                  </select>
                </div>
              </SearchCard>

              {lastOffboard && (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-[6px] border border-[#ffe58f] bg-[#fffbe6] px-4 py-2.5 text-[13px] text-[#ad6800]">
                  <span>
                    <strong>已完成离职吊销（{lastOffboard.username}）</strong>：吊销会话{' '}
                    <strong>{lastOffboard.data.revoked_sessions}</strong> · 撤销代理{' '}
                    <strong>{lastOffboard.data.revoked_delegations}</strong>
                  </span>
                  <button
                    type="button"
                    onClick={() => inspectTrace(lastOffboard.traceId)}
                    className="inline-flex items-center gap-1 rounded-[4px] bg-[#faad14] px-2.5 py-1 text-[12px] font-medium text-white hover:bg-[#d48806]"
                  >
                    <Activity className="h-3.5 w-3.5" />
                    查看日志
                  </button>
                </div>
              )}

              <ProTable
                title="用户与扩展资质管理"
                columns={userColumns}
                data={filteredUsers}
                rowKey={(u) => u.id}
                selectable
                loading={loading}
                onRefresh={() => void loadGovernanceData()}
                exportFilename="ehs-users"
                toolbarLeft={
                  <Button
                    variant="primary"
                    size="md"
                    icon={<Plus className="h-3.5 w-3.5" />}
                    onClick={openCreateUser}
                  >
                    新增用户
                  </Button>
                }
                ariaLabel="用户与资质列表"
              />
            </>
          }
        />

        {/* Create / Edit User Modal */}
        <ModalDialog
          open={userModalOpen}
          onClose={() => setUserModalOpen(false)}
          title={editingUser ? `编辑用户 — ${editingUser.display_name}` : '新增用户'}
        >
          <form onSubmit={handleSaveUser} className="space-y-3.5 text-[13px]">
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="u-un">
                  用户名（全局唯一）
                </label>
                <input
                  id="u-un"
                  required
                  disabled={Boolean(editingUser)}
                  value={uUsername}
                  onChange={(e) => setUUsername(e.target.value)}
                  className="ant-input h-8.5 w-full px-3 font-mono text-[12.5px] disabled:bg-[#f5f5f5]"
                />
              </div>
              <div>
                <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="u-dn">
                  姓名
                </label>
                <input
                  id="u-dn"
                  required
                  autoFocus
                  value={uDisplayName}
                  onChange={(e) => setUDisplayName(e.target.value)}
                  className="ant-input h-8.5 w-full px-3"
                />
              </div>
            </div>

            {!editingUser && (
              <div>
                <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="u-pw">
                  初始密码
                </label>
                <input
                  id="u-pw"
                  type="password"
                  required
                  minLength={6}
                  value={uPassword}
                  onChange={(e) => setUPassword(e.target.value)}
                  className="ant-input h-8.5 w-full px-3"
                />
              </div>
            )}

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="u-ten">
                  所属单位
                </label>
                <select
                  id="u-ten"
                  required
                  value={uTenantId}
                  onChange={(e) => {
                    setUTenantId(e.target.value);
                    setUDeptId('');
                  }}
                  className="ant-input h-8.5 w-full px-2.5"
                >
                  {indentedTenantOptions.map((opt) => (
                    <option key={opt.id} value={opt.id}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="mb-1 block font-medium text-black/80" htmlFor="u-dept">
                  所属部门（可选）
                </label>
                <select
                  id="u-dept"
                  value={uDeptId}
                  onChange={(e) => setUDeptId(e.target.value)}
                  className="ant-input h-8.5 w-full px-2.5"
                >
                  <option value="">暂不指定</option>
                  {userFormDepts.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.name}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="u-tp">
                  人员类型
                </label>
                <select
                  id="u-tp"
                  value={uType}
                  onChange={(e) => setUType(e.target.value as 'INTERNAL' | 'CONTRACTOR')}
                  className="ant-input h-8.5 w-full px-2.5"
                >
                  <option value="INTERNAL">内部员工</option>
                  <option value="CONTRACTOR">外部承包商</option>
                </select>
              </div>
              {editingUser && (
                <div>
                  <label className="mb-1 block font-medium text-black/80" htmlFor="u-st-edit">
                    账号状态
                  </label>
                  <select
                    id="u-st-edit"
                    value={uStatus}
                    onChange={(e) => setUStatus(e.target.value as 'ACTIVE' | 'DISABLED')}
                    className="ant-input h-8.5 w-full px-2.5"
                  >
                    <option value="ACTIVE">正常在职</option>
                    <option value="DISABLED">停用</option>
                  </select>
                </div>
              )}
            </div>

            <div>
              <span className="mb-1.5 block font-medium text-black/80">分配岗位</span>
              <div className="flex flex-wrap gap-2">
                {positions.map((pos) => {
                  const checked = uPositionIds.includes(pos.id);
                  return (
                    <label
                      key={pos.id}
                      className={`inline-flex cursor-pointer items-center gap-1.5 rounded-[5px] border px-2.5 py-1 text-[12.5px] ${
                        checked ? 'brand-soft-bg font-medium' : 'border-[#d9d9d9] bg-white'
                      }`}
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() =>
                          setUPositionIds((prev) =>
                            prev.includes(pos.id)
                              ? prev.filter((id) => id !== pos.id)
                              : [...prev, pos.id]
                          )
                        }
                        className="h-3.5 w-3.5 rounded"
                      />
                      {pos.name}
                    </label>
                  );
                })}
              </div>
            </div>

            {!editingUser && (
              <div>
                <span className="mb-1.5 block font-medium text-black/80">分配角色</span>
                <div className="flex flex-wrap gap-2">
                  {roles.map((role) => {
                    const checked = uRoleIds.includes(role.id);
                    return (
                      <label
                        key={role.id}
                        className={`inline-flex cursor-pointer items-center gap-1.5 rounded-[5px] border px-2.5 py-1 text-[12.5px] ${
                          checked ? 'brand-soft-bg font-medium' : 'border-[#d9d9d9] bg-white'
                        }`}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() =>
                            setURoleIds((prev) =>
                              prev.includes(role.id)
                                ? prev.filter((id) => id !== role.id)
                                : [...prev, role.id]
                            )
                          }
                          className="h-3.5 w-3.5 rounded"
                        />
                        {role.name}
                      </label>
                    );
                  })}
                </div>
              </div>
            )}

            <div className="flex justify-end gap-2 pt-2">
              <Button variant="default" size="md" onClick={() => setUserModalOpen(false)}>
                取消
              </Button>
              <Button type="submit" variant="primary" size="md" loading={savingUser}>
                {savingUser ? '保存中…' : '保 存'}
              </Button>
            </div>
          </form>
        </ModalDialog>

        {/* Reset Password Modal */}
        <ModalDialog
          open={resetPwdTarget !== null}
          onClose={() => setResetPwdTarget(null)}
          title={`重置密码 — ${resetPwdTarget?.display_name || ''}`}
          subtitle="重置后该用户原有登录会话将立即失效"
        >
          <form onSubmit={handleResetPassword} className="space-y-4 text-[13px]">
            <div>
              <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="rp-pw">
                新密码
              </label>
              <input
                id="rp-pw"
                type="password"
                required
                minLength={6}
                autoFocus
                value={resetNewPwd}
                onChange={(e) => setResetNewPwd(e.target.value)}
                placeholder="请输入至少 6 位新密码"
                className="ant-input h-9 w-full px-3"
              />
            </div>
            <div className="flex justify-end gap-2">
              <Button variant="default" size="md" onClick={() => setResetPwdTarget(null)}>
                取消
              </Button>
              <Button type="submit" variant="primary" size="md" loading={resettingPwd}>
                {resettingPwd ? '提交中…' : '确认重置'}
              </Button>
            </div>
          </form>
        </ModalDialog>

        {/* Assign Roles Modal */}
        <ModalDialog
          open={assignRoleTarget !== null}
          onClose={() => setAssignRoleTarget(null)}
          title={`分配角色 — ${assignRoleTarget?.display_name || ''}`}
        >
          <form onSubmit={handleSaveUserRoles} className="space-y-4 text-[13px]">
            <div className="flex flex-wrap gap-2">
              {roles.map((r) => {
                const checked = assignRoleIds.includes(r.id);
                return (
                  <label
                    key={r.id}
                    className={`inline-flex cursor-pointer items-center gap-1.5 rounded-[5px] border px-3 py-1.5 ${
                      checked ? 'brand-soft-bg font-medium' : 'border-[#d9d9d9] bg-white'
                    }`}
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() =>
                        setAssignRoleIds((prev) =>
                          prev.includes(r.id) ? prev.filter((id) => id !== r.id) : [...prev, r.id]
                        )
                      }
                      className="h-3.5 w-3.5 rounded"
                    />
                    {r.name}
                  </label>
                );
              })}
            </div>
            <div className="flex justify-end gap-2">
              <Button variant="default" size="md" onClick={() => setAssignRoleTarget(null)}>
                取消
              </Button>
              <Button type="submit" variant="primary" size="md" loading={savingUserRoles}>
                {savingUserRoles ? '保存中…' : '保 存'}
              </Button>
            </div>
          </form>
        </ModalDialog>

        {/* Assign Positions Modal */}
        <ModalDialog
          open={assignPosTarget !== null}
          onClose={() => setAssignPosTarget(null)}
          title={`分配岗位 — ${assignPosTarget?.display_name || ''}`}
        >
          <form onSubmit={handleSaveUserPositions} className="space-y-4 text-[13px]">
            <div className="flex flex-wrap gap-2">
              {positions.map((pos) => {
                const checked = assignPosIds.includes(pos.id);
                return (
                  <label
                    key={pos.id}
                    className={`inline-flex cursor-pointer items-center gap-1.5 rounded-[5px] border px-3 py-1.5 ${
                      checked ? 'brand-soft-bg font-medium' : 'border-[#d9d9d9] bg-white'
                    }`}
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() =>
                        setAssignPosIds((prev) =>
                          prev.includes(pos.id)
                            ? prev.filter((id) => id !== pos.id)
                            : [...prev, pos.id]
                        )
                      }
                      className="h-3.5 w-3.5 rounded"
                    />
                    {pos.name}
                  </label>
                );
              })}
            </div>
            <div className="flex justify-end gap-2">
              <Button variant="default" size="md" onClick={() => setAssignPosTarget(null)}>
                取消
              </Button>
              <Button type="submit" variant="primary" size="md" loading={savingUserPos}>
                {savingUserPos ? '保存中…' : '保 存'}
              </Button>
            </div>
          </form>
        </ModalDialog>

        {/* Update Special Cert Modal */}
        <ModalDialog
          open={certTarget !== null}
          onClose={() => setCertTarget(null)}
          title={`维护扩展资质属性 — ${certTarget?.display_name || ''}`}
        >
          <form onSubmit={handleSaveCert} className="space-y-4 text-[13px]">
            <div>
              <label className="mb-1 block font-medium text-black/80" htmlFor="ct-k">
                证书类型
              </label>
              <select
                id="ct-k"
                value={certKey}
                onChange={(e) => setCertKey(e.target.value)}
                className="ant-input h-9 w-full px-2.5"
              >
                {Object.entries(CERT_LABELS).map(([k, label]) => (
                  <option key={k} value={k}>
                    {label}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="mb-1 block font-medium text-black/80" htmlFor="ct-dt">
                有效期至
              </label>
              <input
                id="ct-dt"
                type="date"
                required
                value={certValidUntil}
                onChange={(e) => setCertValidUntil(e.target.value)}
                className="ant-input h-9 w-full px-3"
              />
            </div>
            <div className="flex justify-end gap-2">
              <Button variant="default" size="md" onClick={() => setCertTarget(null)}>
                取消
              </Button>
              <Button type="submit" variant="primary" size="md" loading={savingCert}>
                {savingCert ? '保存中…' : '保 存'}
              </Button>
            </div>
          </form>
        </ModalDialog>

        {/* User Attachments Modal */}
        <ModalDialog
          open={userAttTarget !== null}
          onClose={() => setUserAttTarget(null)}
          title={`人员图片 / 附件管理 — ${userAttTarget?.display_name || ''}`}
          subtitle="通过动态存储渠道上传，切换 MinIO / OSS / COS 后历史附件仍可正常展示"
        >
          {userAttTarget && (
            <div className="space-y-3 text-xs">
              <FileUploadWidget
                bizType="USER_ATTACHMENT"
                bizId={userAttTarget.id}
                tenantId={userAttTarget.tenant_id}
                label="上传头像 / 证件 / 附件"
                value={userAttList}
                onChange={setUserAttList}
              />
              <div className="flex justify-end border-t border-[#f0f0f0] pt-3">
                <Button variant="primary" size="md" onClick={() => setUserAttTarget(null)}>
                  完成
                </Button>
              </div>
            </div>
          )}
        </ModalDialog>

        {/* Offboard Confirmation Modal */}
        <ModalDialog
          open={offboardTarget !== null}
          onClose={() => setOffboardTarget(null)}
          title="确认执行一键离职安全吊销"
          subtitle="操作生效后，该用户的全部会话与授权代理将立即失效"
        >
          {offboardTarget && (
            <form onSubmit={handleConfirmOffboard} className="space-y-4 text-[13px]">
              <div className="rounded-[6px] border border-[#ffccc7] bg-[#fff2f0] p-3 text-[#820014]">
                即将离职禁用用户：<strong>{offboardTarget.display_name}</strong>（
                <code className="font-mono">{offboardTarget.username}</code>）。
              </div>
              <div>
                <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="off-reason">
                  离职原因 / 审计备注
                </label>
                <input
                  id="off-reason"
                  required
                  value={offboardReason}
                  onChange={(e) => setOffboardReason(e.target.value)}
                  className="ant-input h-9 w-full px-3"
                />
              </div>
              <div className="flex justify-end gap-2 pt-2">
                <Button variant="default" size="md" autoFocus onClick={() => setOffboardTarget(null)}>
                  取消
                </Button>
                <button
                  type="submit"
                  disabled={offboarding}
                  className="h-8.5 rounded-[6px] bg-[#ff4d4f] px-4 font-medium text-white hover:bg-[#cf1322] disabled:opacity-50"
                >
                  {offboarding ? '吊销中…' : '确认一键离职'}
                </button>
              </div>
            </form>
          )}
        </ModalDialog>
        {denyTarget && denyTarget.subjectType === 'USER' && (
          <DataDenyModal
            open
            onClose={() => setDenyTarget(null)}
            subjectType="USER"
            subjectId={denyTarget.subjectId}
            subjectName={denyTarget.subjectName}
            tenantId={denyTarget.tenantId}
          />
        )}
      </>
    );
  }

  // MODE 2: Roles, 8-level Data Scope & Field Masking + Menu/Button Binding
  if (mode === 'roles') {
    return (
      <div className="space-y-3.5">
        <SearchCard onSearch={() => void loadGovernanceData()} onReset={() => setKeyword('')}>
          <div className="flex items-center gap-2">
            <label className="text-[13px] text-black/75" htmlFor="r-kw">
              角色名称/编码:
            </label>
            <input
              id="r-kw"
              value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
              placeholder="搜索角色名称或编码"
              className="ant-input h-8 w-52 px-2.5 text-[13px]"
            />
          </div>
        </SearchCard>

        <ProTable
          title="角色与数据权限管理"
          columns={roleColumns}
          data={filteredRoles}
          rowKey={(r) => r.id}
          selectable
          loading={loading}
          onRefresh={() => void loadGovernanceData()}
          exportFilename="ehs-roles"
          toolbarLeft={
            <Button variant="primary" size="md" icon={<Plus className="h-3.5 w-3.5" />} onClick={openCreateRole}>
              新增角色
            </Button>
          }
          ariaLabel="角色与数据权限列表"
        />

        {/* Create / Edit Role Modal */}
        <ModalDialog
          open={roleModalOpen}
          onClose={() => setRoleModalOpen(false)}
          title={editingRole ? `编辑角色 — ${editingRole.name}` : '新增角色'}
          maxWidthClass="w-[min(94vw,44rem)]"
        >
          <form onSubmit={handleSaveRole} className="space-y-3.5 text-[13px]">
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="r-name">
                  角色名称
                </label>
                <input
                  id="r-name"
                  required
                  autoFocus
                  value={rName}
                  onChange={(e) => setRName(e.target.value)}
                  placeholder="例如 厂级安全主管"
                  className="ant-input h-8.5 w-full px-3"
                />
              </div>
              <div>
                <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="r-code">
                  角色编码
                </label>
                <input
                  id="r-code"
                  required
                  disabled={Boolean(editingRole)}
                  value={rCode}
                  onChange={(e) => setRCode(e.target.value)}
                  className="ant-input h-8.5 w-full px-3 font-mono text-[12.5px] disabled:bg-[#f5f5f5]"
                />
              </div>
            </div>

            {!editingRole && (
              <div>
                <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="r-ten">
                  所属单位
                </label>
                <select
                  id="r-ten"
                  required
                  value={rTenantId}
                  onChange={(e) => setRTenantId(e.target.value)}
                  className="ant-input h-8.5 w-full px-2.5"
                >
                  {indentedTenantOptions.map((opt) => (
                    <option key={opt.id} value={opt.id}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>
            )}

            <div className="grid grid-cols-3 gap-3">
              <div>
                <label className="tian-required mb-1 block font-medium text-black/80" htmlFor="r-scope">
                  数据可见范围
                </label>
                <select
                  id="r-scope"
                  value={rScopeType}
                  onChange={(e) => setRScopeType(e.target.value)}
                  className="ant-input h-8.5 w-full px-2"
                >
                  {DATA_SCOPE_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="mb-1 block font-medium text-black/80" htmlFor="r-mc">
                  预估费用可见性
                </label>
                <select
                  id="r-mc"
                  value={rMaskCost}
                  onChange={(e) => setRMaskCost(e.target.value)}
                  className="ant-input h-8.5 w-full px-2"
                >
                  {MASK_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="mb-1 block font-medium text-black/80" htmlFor="r-mr">
                  上报人实名可见性
                </label>
                <select
                  id="r-mr"
                  value={rMaskReporter}
                  onChange={(e) => setRMaskReporter(e.target.value)}
                  className="ant-input h-8.5 w-full px-2"
                >
                  {MASK_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div>
              <label className="mb-1 block font-medium text-black/80" htmlFor="r-desc">
                角色说明
              </label>
              <input
                id="r-desc"
                value={rDesc}
                onChange={(e) => setRDesc(e.target.value)}
                className="ant-input h-8.5 w-full px-3"
              />
            </div>

            <div>
              <div className="mb-1.5 flex items-center justify-between">
                <span className="font-medium text-black/80">菜单与按钮权限树</span>
                <span className="text-[12px] text-black/45">已勾选 {rMenuIds.length} 项</span>
              </div>
              <MenuCheckboxTree
                nodes={menusTree}
                checkedIds={rMenuIds}
                onChange={setRMenuIds}
              />
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <Button variant="default" size="md" onClick={() => setRoleModalOpen(false)}>
                取消
              </Button>
              <Button type="submit" variant="primary" size="md" loading={savingRole}>
                {savingRole ? '保存中…' : '保 存'}
              </Button>
            </div>
          </form>
        </ModalDialog>

        {/* Dedicated Assign Menu Permissions Modal */}
        <ModalDialog
          open={roleMenusTarget !== null}
          onClose={() => setRoleMenusTarget(null)}
          title={`分配菜单与按钮权限 — ${roleMenusTarget?.name || ''}`}
          subtitle="勾选目录、菜单及页面内按钮权限，保存后即时生效"
          maxWidthClass="w-[min(94vw,42rem)]"
        >
          <form onSubmit={handleSaveRoleMenus} className="space-y-4 text-[13px]">
            <MenuCheckboxTree
              nodes={menusTree}
              checkedIds={roleMenusChecked}
              onChange={setRoleMenusChecked}
            />
            <div className="flex items-center justify-between pt-1">
              <span className="text-[12px] text-black/50">
                当前已勾选 <strong>{roleMenusChecked.length}</strong> 项
              </span>
              <div className="flex gap-2">
                <Button variant="default" size="md" onClick={() => setRoleMenusTarget(null)}>
                  取消
                </Button>
                <Button type="submit" variant="primary" size="md" loading={savingRoleMenus}>
                  {savingRoleMenus ? '保存中…' : '保存授权'}
                </Button>
              </div>
            </div>
          </form>
        </ModalDialog>
        {denyTarget && denyTarget.subjectType === 'ROLE' && (
          <DataDenyModal
            open
            onClose={() => setDenyTarget(null)}
            subjectType="ROLE"
            subjectId={denyTarget.subjectId}
            subjectName={denyTarget.subjectName}
            tenantId={denyTarget.tenantId}
          />
        )}
      </div>
    );
  }

  // MODE 3: 互斥规则与代理
  if (mode === 'sod-delegations') {
    return (
      <div className="space-y-3.5">
        <div className="flex items-start gap-2.5 rounded-[6px] border border-[#91caff] bg-[#e6f4ff] px-4 py-2.5 text-[13px] text-[#0958d9]">
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-[#1677ff]" />
          <span>
            互斥规则用于防止「自己申请自己审批」「自己整改自己验收」；临时代理用于负责人休假时把审批权限临时交给有资质的同事。
          </span>
        </div>

        <div className="ant-card flex items-center justify-between px-4 py-2.5">
          <div className="flex items-center gap-1 rounded-[6px] bg-[#f5f5f5] p-0.5 text-[13px]">
            <button
              type="button"
              onClick={() => setSodSubTab('sod')}
              className={`rounded-[4px] px-3.5 py-1 transition-colors ${
                sodSubTab === 'sod'
                  ? 'bg-white font-semibold text-black/88 shadow-xs'
                  : 'text-black/60 hover:text-black'
              }`}
            >
              互斥规则 ({sodRules.length})
            </button>
            <button
              type="button"
              onClick={() => setSodSubTab('delegations')}
              className={`rounded-[4px] px-3.5 py-1 transition-colors ${
                sodSubTab === 'delegations'
                  ? 'bg-white font-semibold text-black/88 shadow-xs'
                  : 'text-black/60 hover:text-black'
              }`}
            >
              临时代理 ({delegations.length})
            </button>
          </div>
        </div>

        {sodSubTab === 'sod' ? (
          <ProTable
            title="静态与动态互斥规则台账"
            columns={sodColumns}
            data={sodRules}
            rowKey={(r) => r.id}
            loading={loading}
            onRefresh={() => void loadGovernanceData()}
            exportFilename="ehs-sod-rules"
            ariaLabel="互斥规则表"
          />
        ) : (
          <ProTable
            title="临时代理授权记录"
            columns={delegationColumns}
            data={delegations}
            rowKey={(d) => d.id}
            loading={loading}
            onRefresh={() => void loadGovernanceData()}
            exportFilename="ehs-delegations"
            ariaLabel="临时代理列表"
          />
        )}
      </div>
    );
  }

  // MODE 4: 权限检测工具
  return (
    <div className="space-y-3.5">
      <div className="flex items-start gap-2.5 rounded-[6px] border border-[#91caff] bg-[#e6f4ff] px-4 py-2.5 text-[13px] text-[#0958d9]">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-[#1677ff]" />
        <span>
          输入人员、公司和操作，快速排查「为什么某人看不到数据或点不了按钮」，无需切换他的账号登录。
        </span>
      </div>

      <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-12">
        <form onSubmit={handleRunSimulation} className="ant-card space-y-4 p-5 lg:col-span-5">
          <div className="flex items-center gap-2 border-b border-[#f0f0f0] pb-3">
            <ShieldCheck className="h-4.5 w-4.5 text-[#1677ff]" />
            <div>
              <h2 className="text-[14.5px] font-semibold text-black/88">权限检测工具</h2>
              <p className="text-[12px] text-black/45">模拟核验指定人员对目标单位的访问与操作权限</p>
            </div>
          </div>

          <div>
            <label className="tian-required mb-1 block text-[13px] font-medium text-black/80" htmlFor="sim-user">
              选择人员
            </label>
            <select
              id="sim-user"
              required
              value={simUserId}
              onChange={(e) => setSimUserId(e.target.value)}
              className="ant-input h-9 w-full px-2.5 text-[13px]"
            >
              {users.map((u) => (
                <option key={u.id} value={u.id}>
                  {u.display_name}（{u.username}）
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="tian-required mb-1 block text-[13px] font-medium text-black/80" htmlFor="sim-tenant">
              目标单位
            </label>
            <select
              id="sim-tenant"
              required
              value={simTenantId}
              onChange={(e) => setSimTenantId(e.target.value)}
              className="ant-input h-9 w-full px-2.5 text-[13px]"
            >
              {indentedTenantOptions.map((opt) => (
                <option key={opt.id} value={opt.id}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="tian-required mb-1 block text-[13px] font-medium text-black/80" htmlFor="sim-perm">
              检测操作权限
            </label>
            <select
              id="sim-perm"
              value={simPermCode}
              onChange={(e) => setSimPermCode(e.target.value)}
              className="ant-input h-9 w-full px-2.5 font-mono text-[12.5px]"
            >
              {permissions.length > 0 ? (
                permissions.map((p) => (
                  <option key={p.id} value={p.code}>
                    {p.description || p.code}（{p.code}）
                  </option>
                ))
              ) : (
                <>
                  <option value="ehs:hazard:read">查看业务数据（ehs:hazard:read）</option>
                  <option value="ehs:hazard:create">新增业务数据（ehs:hazard:create）</option>
                  <option value="ehs:hazard:rectify">处理业务数据（ehs:hazard:rectify）</option>
                  <option value="ehs:hazard:close">审批闭环（ehs:hazard:close）</option>
                </>
              )}
            </select>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block text-[13px] font-medium text-black/80" htmlFor="sim-risk">
                业务风险等级
              </label>
              <select
                id="sim-risk"
                value={simRiskLevel}
                onChange={(e) => setSimRiskLevel(e.target.value)}
                className="ant-input h-9 w-full px-2.5 text-[13px]"
              >
                <option value="">不指定</option>
                <option value="1">低风险 L1</option>
                <option value="2">一般风险 L2</option>
                <option value="3">较大风险 L3</option>
                <option value="4">重大风险 L4</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block text-[13px] font-medium text-black/80" htmlFor="sim-cert">
                要求资质证书
              </label>
              <select
                id="sim-cert"
                value={simRequiredCert}
                onChange={(e) => setSimRequiredCert(e.target.value)}
                className="ant-input h-9 w-full px-2.5 text-[13px]"
              >
                <option value="">不限</option>
                {Object.entries(CERT_LABELS).map(([k, label]) => (
                  <option key={k} value={k}>
                    {label}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <Button
            type="submit"
            variant="primary"
            size="lg"
            block
            loading={simRunning}
            disabled={!simUserId || !simTenantId}
            icon={<Play className="h-3.5 w-3.5" />}
          >
            {simRunning ? '检测中…' : '执行权限检测'}
          </Button>
        </form>

        <div className="ant-card p-5 lg:col-span-7">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#f0f0f0] pb-3">
            <h2 className="text-[14.5px] font-semibold text-black/88">逐步判定结果</h2>
            {simResult && (
              <Button
                variant="default"
                size="sm"
                icon={<Activity className="h-3.5 w-3.5 text-[#1677ff]" />}
                onClick={() => inspectTrace(simResult.traceId)}
              >
                查看调用链路
              </Button>
            )}
          </div>

          {!simResult ? (
            <div className="py-16 text-center text-[13px] text-black/45">
              请在左侧选择人员、目标单位与操作并点击「执行权限检测」，即可逐步查看放行或拦截原因。
            </div>
          ) : (
            <div className="mt-4 space-y-5">
              <div
                className={`flex items-center justify-between rounded-[6px] border px-4 py-3 ${
                  simResult.data.allowed
                    ? 'border-[#b7eb8f] bg-[#f6ffed] text-[#135200]'
                    : 'border-[#ffccc7] bg-[#fff2f0] text-[#820014]'
                }`}
              >
                <div className="flex items-center gap-2.5">
                  {simResult.data.allowed ? (
                    <CheckCircle2 className="h-5 w-5 text-[#52c41a]" />
                  ) : (
                    <XCircle className="h-5 w-5 text-[#ff4d4f]" />
                  )}
                  <div>
                    <div className="text-[14px] font-semibold">
                      检测结果：{simResult.data.allowed ? '允许操作' : '禁止操作'}
                    </div>
                    <div className="text-[12.5px] opacity-85">{simResult.data.decision_reason}</div>
                  </div>
                </div>
              </div>

              <ol className="relative ml-3 space-y-4 border-l-2 border-[#f0f0f0] pl-6">
                {simResult.data.decision_chain.map((step, idx) => (
                  <li key={`${step.step}-${idx}`} className="relative">
                    <span
                      className={`absolute -left-[33px] flex h-5 w-5 items-center justify-center rounded-full border-2 bg-white text-[11px] font-bold ${
                        step.passed
                          ? 'border-[#52c41a] text-[#52c41a]'
                          : 'border-[#ff4d4f] text-[#ff4d4f]'
                      }`}
                    >
                      {step.passed ? '✓' : '✕'}
                    </span>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-[13px] font-semibold text-black/88">
                        {idx + 1}. {step.step}
                      </span>
                      <StatusTag tone={step.passed ? 'green' : 'red'}>
                        {step.passed ? '通过' : '拦截'}
                      </StatusTag>
                    </div>
                    <p className="mt-1 text-[12.5px] text-black/60">{step.detail}</p>
                  </li>
                ))}
              </ol>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
