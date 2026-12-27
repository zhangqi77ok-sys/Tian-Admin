export type RouteId =
  | 'dashboard'
  | 'tenants'
  | 'org-grids'
  | 'positions'
  | 'users'
  | 'qualifications'
  | 'roles'
  | 'menus'
  | 'dicts'
  | 'storage'
  | 'sod-delegations'
  | 'simulator'
  | 'forms'
  | 'workflows'
  | 'wf_tasks'
  | 'iot'
  | 'platform-kernel'
  | 'scheduler'
  | 'ai-assistant'
  | 'ai-hub'
  | 'ai-eval'
  | 'open-platform'
  | 'traces'
  | 'audit-logs';

export type NavTab = RouteId;

export type SidebarTheme = 'dark' | 'light';
export type AccentPreset = 'blue' | 'cyan' | 'green';
export type TableDensity = 'compact' | 'default' | 'comfortable';

export interface ThemeSettings {
  sidebarTheme: SidebarTheme;
  accent: AccentPreset;
  density: TableDensity;
  showTagsView: boolean;
}

export interface LoginRequest {
  username: string;
  password: string;
  root_tenant_id?: string | null;
  tenant_code?: string | null;
  target_tenant_id?: string | null;
  totp_code?: string | null;
}

export interface TokenPairResponse {
  access_token: string;
  refresh_token: string;
  token_type: string;
  expires_in: number;
  user_id: string;
  actor_tenant_id: string;
  effective_tenant_id: string;
  root_tenant_id: string;
  effective_tenant_path: string;
  db_shard_key: string;
  perm_version: number;
  mfa_verified: boolean;
  is_super_admin?: boolean;
  signed_internal_context: string;
}

export interface AccessibleTenantOut {
  tenant_id: string;
  code: string;
  name: string;
  tenant_type: string;
  path: string;
  db_shard_key: string;
  is_home_tenant: boolean;
  access_via: string;
}

export interface ModuleDataScope {
  scope_type: string;
  allow_subtree_read: boolean;
  allowed_tenant_ids: string[];
  allowed_tenant_path_prefix?: string | null;
  allowed_dept_ids: string[];
  allowed_site_ids: string[];
  include_self: boolean;
}

export interface CompiledAuthzSnapshot {
  user_id: string;
  actor_tenant_id: string;
  root_tenant_id: string;
  effective_tenant_id: string;
  effective_tenant_path: string;
  db_shard_key: string;
  perm_version: number;
  feature_flags: string[];
  action_perms: string[];
  abac_facts: Record<string, unknown>;
  data_scopes: Record<string, ModuleDataScope>;
  field_policies: Record<string, Record<string, string> | string>;
  dynamic_sod_rules: Record<string, unknown>[];
  delegated_from: string[];
}

export interface MeSnapshotResponse {
  snapshot: CompiledAuthzSnapshot;
  internal_context_token?: string;
  signed_internal_context?: string;
  user?: UserOut;
}

export interface TenantOut {
  id: string;
  code: string;
  name: string;
  tenant_type: 'GROUP' | 'SUBSIDIARY' | 'PLANT' | string;
  parent_id: string | null;
  root_tenant_id: string;
  path: string;
  depth: number;
  isolation_mode: 'SHARED_ROW' | 'DEDICATED_SCHEMA' | 'DEDICATED_DB' | string;
  db_shard_key: string;
  schema_name: string | null;
  vector_namespace: string | null;
  feature_flags: string[];
  allow_group_drilldown: boolean;
  status: string;
  quotas: Record<string, unknown>;
  tenant_no?: number | null;
  is_platform?: boolean;
  menu_count?: number;
  tenant_type_label?: string | null;
  isolation_mode_label?: string | null;
  status_label?: string | null;
  created_at: string;
  updated_at: string;
}

export interface TenantCreate {
  code: string;
  name: string;
  tenant_type: 'GROUP' | 'SUBSIDIARY' | 'PLANT';
  parent_id?: string | null;
  isolation_mode: 'SHARED_ROW' | 'DEDICATED_SCHEMA' | 'DEDICATED_DB';
  db_shard_key?: string | null;
  feature_flags: string[];
  allow_group_drilldown: boolean;
}

export interface DrilldownCheckResponse {
  allowed: boolean;
  reason: string;
  actor_scope_path: string;
  target_tenant_id: string;
  target_path: string;
}

export interface DepartmentOut {
  id: string;
  tenant_id: string;
  root_tenant_id: string;
  code: string;
  name: string;
  parent_id: string | null;
  dept_path: string;
  depth: number;
  status: string;
  created_at: string;
}

export interface SiteGridOut {
  id: string;
  tenant_id: string;
  root_tenant_id: string;
  code: string;
  name: string;
  parent_id: string | null;
  site_path: string;
  depth: number;
  risk_grade: string;
  geo_fence: Record<string, unknown> | null;
  status: string;
  created_at: string;
}

export interface UserOut {
  id: string;
  tenant_id: string;
  root_tenant_id: string;
  dept_id: string | null;
  extra_dept_ids: string[];
  site_ids: string[];
  username: string;
  display_name: string;
  user_type: string;
  contractor_valid_until: string | null;
  safety_exam_passed: boolean;
  mfa_enabled: boolean;
  abac_certs: Record<string, unknown>;
  status: string;
  is_super_admin?: boolean;
  position_ids?: string[];
  position_names?: string[];
  role_ids?: string[];
  role_names?: string[];
  user_type_label?: string | null;
  status_label?: string | null;
  created_at: string;
}

export interface PermissionOut {
  id: string;
  code: string;
  service_name: string;
  perm_type: string;
  risk_tier: string;
  package_feature_key: string | null;
  description: string;
}

export interface RoleDataScopeInput {
  module_key: string;
  scope_type: string;
  custom_tenant_ids: string[];
  custom_dept_ids: string[];
  custom_site_ids: string[];
  abac_expr?: Record<string, unknown> | null;
}

export interface RoleOut {
  id: string;
  tenant_id: string;
  root_tenant_id: string;
  code: string;
  name: string;
  is_template: boolean;
  source_template_id: string | null;
  field_mask_policy: Record<string, unknown>;
  is_system: boolean;
  description: string;
  permission_codes: string[];
  menu_ids?: string[];
  data_scopes: RoleDataScopeInput[];
}

export interface SoDRuleOut {
  id: string;
  root_tenant_id: string;
  code: string;
  name: string;
  rule_type: string;
  conflict_items: string[];
  enforcement_mode: string;
  is_active: boolean;
  created_at: string;
}

export interface DelegationOut {
  id: string;
  root_tenant_id: string;
  tenant_id: string;
  delegator_id: string;
  delegatee_id: string;
  scope_modules: string[];
  required_cert_keys: string[];
  require_same_cert: boolean;
  valid_from: string;
  valid_until: string;
  status: string;
  reason: string;
  created_at: string;
}

export interface OffboardResponse {
  user_id: string;
  root_tenant_id: string;
  status: string;
  revoked_sessions: number;
  revoked_delegations: number;
  new_perm_version: number;
  event_id: string;
}

export interface SimulationStep {
  step: string;
  passed: boolean;
  detail: string;
}

export interface SimulatePermissionResponse {
  allowed: boolean;
  user_id: string;
  target_tenant_id: string;
  perm_code: string;
  decision_reason: string;
  decision_chain: SimulationStep[];
  effective_perm_version: number;
  matched_data_scope?: Record<string, unknown> | null;
  applied_field_policy: Record<string, string>;
}

export interface AuditLogOut {
  id: string;
  seq_no: number;
  tenant_id: string;
  root_tenant_id: string;
  actor_id: string;
  actor_type: string;
  action: string;
  resource_type: string;
  resource_id: string;
  is_cross_tenant: boolean;
  target_tenant_id: string | null;
  trace_id: string | null;
  before_snapshot: Record<string, unknown> | null;
  after_snapshot: Record<string, unknown> | null;
  prev_hash: string;
  entry_hash: string;
  action_label?: string | null;
  created_at: string;
}

export interface DictTypeOut {
  id: string;
  code: string;
  name: string;
  is_tree: boolean;
  status: string;
  remark: string;
  created_at?: string;
}

export interface DictItemOut {
  id: string;
  dict_type_code: string;
  parent_id: string | null;
  path?: string;
  label: string;
  value: string;
  sort_order: number;
  tag_color: string;
  status: string;
  remark?: string;
  children?: DictItemOut[];
}

export interface DictMapEntry {
  label: string;
  tag_color?: string;
  parent_id?: string | null;
}

export type DictMap = Record<string, Record<string, DictMapEntry>>;

export interface MenuOut {
  id: string;
  parent_id: string | null;
  menu_type: 'DIR' | 'MENU' | 'BUTTON' | string;
  title: string;
  route_key: string | null;
  route_path: string | null;
  icon: string | null;
  perm_code: string | null;
  sort_order: number;
  visible: boolean;
  status: string;
  created_at?: string;
  children?: MenuOut[];
}

export interface PositionOut {
  id: string;
  tenant_id: string;
  root_tenant_id: string;
  code: string;
  name: string;
  sort_order: number;
  status: string;
  status_label?: string | null;
  remark: string;
  created_at?: string;
}

export interface AuditChainVerifyResponse {
  tenant_id: string;
  valid: boolean;
  checked_entries: number;
  broken_at_seq?: number | null;
  broken_entry_id?: string | null;
  detail: string;
}

export interface HazardRecord {
  id: string;
  root_tenant_id: string;
  tenant_id: string;
  tenant_path: string;
  record_no: string;
  title: string;
  risk_level: number;
  biz_status: string;
  dept_id: string | null;
  site_id: string | null;
  reporter_id: string;
  rectifier_id: string | null;
  verifier_id: string | null;
  reporter_real_name?: string | null;
  estimated_cost?: number | string | null;
  form_schema_key: string;
  form_data: Record<string, unknown>;
  row_version: number;
  created_by_agent: boolean;
  created_at: string;
  updated_at: string;
}

export interface HitlRequest {
  id: string;
  root_tenant_id?: string;
  tenant_id: string;
  requester_user_id?: string;
  initiator_user_id?: string;
  tool_code: string;
  tool_args?: Record<string, unknown>;
  sanitized_args?: Record<string, unknown>;
  risk_tier?: string;
  status: string;
  reason?: string | null;
  approver_user_id?: string | null;
  approved_by?: string | null;
  decision_reason?: string | null;
  hazard_id?: string | null;
  created_at: string;
  updated_at?: string;
}

export type SpanKind = 'SERVER' | 'CLIENT' | 'DB' | 'CACHE' | 'INTERNAL' | 'EVENT';
export type SpanStatus = 'OK' | 'ERROR';

export interface SpanRecord {
  trace_id: string;
  span_id: string;
  parent_span_id: string | null;
  service_name: string;
  operation: string;
  kind: SpanKind | string;
  status: SpanStatus | string;
  start_time_ms: number;
  end_time_ms: number;
  duration_ms: number;
  tenant_id?: string | null;
  root_tenant_id?: string | null;
  user_id?: string | null;
  db_shard_key?: string | null;
  http_method?: string | null;
  http_path?: string | null;
  http_status?: number | null;
  error_type?: string | null;
  error_message?: string | null;
  attributes: Record<string, unknown>;
}

export interface TraceSummary {
  trace_id: string;
  start_time_ms: number;
  total_duration_ms: number;
  status: SpanStatus | string;
  services: string[];
  shards: string[];
  span_count: number;
  root_operation?: string;
  tenant_id?: string | null;
  http_status?: number | null;
  root_cause_span?: SpanRecord | null;
}

export interface TraceDetail {
  trace_id: string;
  start_time_ms: number;
  total_duration_ms: number;
  status: SpanStatus | string;
  services: string[];
  shards: string[];
  span_count: number;
  root_cause_span: SpanRecord | null;
  spans: SpanRecord[];
  audit_logs?: AuditLogOut[];
}

export interface RequestLogEntry {
  id: string;
  timestamp: number;
  service: 'iam-service' | 'hazard-service' | 'unknown';
  method: string;
  path: string;
  status: number;
  durationMs: number;
  traceId: string;
  spanId: string;
  ok: boolean;
  errorMessage?: string;
  tenantId?: string | null;
  dbShardKey?: string | null;
}

export interface ApiErrorEvent {
  id: string;
  timestamp: number;
  status: number;
  method: string;
  path: string;
  reason: string;
  traceId: string;
  service: string;
}

export interface DemoPersona {
  id: string;
  label: string;
  roleTitle: string;
  username: string;
  password: string;
  tenantCode?: string;
  badge: string;
  badgeColor: 'sky' | 'emerald' | 'amber' | 'rose' | 'violet' | 'slate';
  description: string;
}
