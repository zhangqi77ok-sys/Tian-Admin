import type { DemoPersona } from '../types/api';

/**
 * Demo Personas matching `iam_service/seed.py` (`seed_demo_data`).
 * All demo accounts use password `Demo@123456`.
 */
export const DEMO_PERSONAS: DemoPersona[] = [
  {
    id: 'director_a',
    label: '集团安全总监',
    roleTitle: '张明 · 华兴化工集团 (TENANT_SUBTREE)',
    username: 'director_a',
    password: 'Demo@123456',
    tenantCode: 'group-a',
    badge: '集团全域',
    badgeColor: 'sky',
    description: '华兴化工集团安全总监，shard_01，持有效 safety_officer 资质，支持下钻与 AI HITL 审批',
  },
  {
    id: 'officer_p1',
    label: '一厂安全员',
    roleTitle: '李华 · 一厂罐区 (TENANT + 字段脱敏)',
    username: 'officer_p1',
    password: 'Demo@123456',
    tenantCode: 'plant-1',
    badge: '分片01',
    badgeColor: 'emerald',
    description: '一厂本租户可见，reporter_real_name=HIDDEN、estimated_cost=MASKED，可触发动态 SoD 403',
  },
  {
    id: 'grid_p1',
    label: '属地网格员',
    roleTitle: '王强 · 一厂罐区 (SITE_GRID)',
    username: 'grid_p1',
    password: 'Demo@123456',
    tenantCode: 'plant-1',
    badge: '网格隔离',
    badgeColor: 'amber',
    description: '仅可见绑定的高危属地网格 (p1_tank_zone_a 及其子网格) 隐患，敏感字段脱敏/隐藏',
  },
  {
    id: 'expired_auditor',
    label: '资质过期审核员',
    roleTitle: '赵敏 · 一厂罐区 (ABAC 证书过期)',
    username: 'expired_auditor',
    password: 'Demo@123456',
    tenantCode: 'plant-1',
    badge: '证书过期',
    badgeColor: 'rose',
    description: '持有过期 safety_officer 证书，验收高危隐患时触发 ABAC 403 拦截并生成全链路报错',
  },
  {
    id: 'contractor_p1',
    label: '外部承包商',
    roleTitle: '陈刚 · 一厂罐区 (未通过安全考试 403)',
    username: 'contractor_p1',
    password: 'Demo@123456',
    tenantCode: 'plant-1',
    badge: '准入拦截',
    badgeColor: 'violet',
    description: '外部承包商 (safety_exam_passed=false)，登录即触发安全准入 403 拦截测试',
  },
  {
    id: 'admin_b',
    label: '集团B管理员',
    roleTitle: '周涛 · 北方制造集团 (shard_02)',
    username: 'admin_b',
    password: 'Demo@123456',
    tenantCode: 'group-b',
    badge: '分片02',
    badgeColor: 'slate',
    description: '物理隔离于 shard_02，用于验证多租户分片物理路由与跨集团访问 403 阻断',
  },
];
