import React, { useState } from 'react';
import {
  Activity,
  Building2,
  Lock,
  ShieldCheck,
  ShieldHalf,
  User,
} from 'lucide-react';
import { useApp } from '../context/AppContext';
import { Button } from '../components/ui/Button';

/**
 * Clean Production Enterprise Split Login Page (Username + Password only).
 */
export const LoginPage: React.FC = () => {
  const { login, authLoading, authExpiredMessage, clearAuthExpiredMessage } = useApp();

  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [formErr, setFormErr] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setFormErr(null);
    clearAuthExpiredMessage();
    try {
      await login({
        username: username.trim(),
        password,
      });
    } catch (err) {
      setFormErr(err instanceof Error ? err.message : '用户名或密码错误，请重试');
    }
  };

  return (
    <div className="flex min-h-screen bg-[#f0f2f5]">
      {/* Left Enterprise Brand Showcase (#001529) */}
      <div className="hidden w-[460px] shrink-0 flex-col justify-between bg-gradient-to-b from-[#001529] via-[#002140] to-[#001529] p-10 text-white lg:flex">
        <div>
          <div className="flex items-center gap-3">
            <div
              className="flex h-10 w-10 items-center justify-center rounded-[8px] shadow-md"
              style={{ backgroundColor: 'var(--brand-primary)' }}
            >
              <ShieldHalf className="h-5 w-5 text-white" />
            </div>
            <div>
              <div className="text-[18px] font-bold tracking-tight">企业多租户管理平台</div>
              <div className="text-[12px] text-white/55">Enterprise Multi-Tenant Admin Platform</div>
            </div>
          </div>

          <h1 className="mt-10 text-[26px] leading-snug font-bold tracking-tight">
            企业级多租户组织权限
            <br />与全链路可观测治理底座
          </h1>
          <p className="mt-3 text-[13.5px] leading-relaxed text-white/70">
            面向中大型集团化组织，提供多租户层级隔离、精细化权限与菜单授权、统一字典码表及不可篡改审计追踪能力，支撑业务模块快速接入。
          </p>

          <div className="mt-8 space-y-3.5 text-[13px]">
            {[
              {
                icon: Building2,
                title: '多租户层级隔离',
                desc: '支持集团—子公司—基地多级架构与独立菜单权限上限控制',
              },
              {
                icon: ShieldCheck,
                title: '精细化权限与组织治理',
                desc: '内置角色菜单树、数据范围隔离、互斥校验与敏感字段脱敏',
              },
              {
                icon: Activity,
                title: '全链路追踪与不可篡改审计',
                desc: '端到端还原请求链路与数据库耗时，关键操作哈希链防篡改留痕',
              },
            ].map((item) => {
              const Icon = item.icon;
              return (
                <div
                  key={item.title}
                  className="flex items-start gap-3 rounded-[8px] border border-white/10 bg-white/5 p-3.5"
                >
                  <Icon className="mt-0.5 h-4 w-4 shrink-0 text-[#4096ff]" />
                  <div>
                    <div className="font-semibold text-white">{item.title}</div>
                    <div className="mt-0.5 text-[12px] text-white/60">{item.desc}</div>
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        <div className="text-[12px] text-white/45">
          © 2026 企业多租户管理平台 · 保留所有权利
        </div>
      </div>

      {/* Right Clean Production Login Card */}
      <div className="flex flex-1 flex-col items-center justify-center p-6">
        <div className="w-full max-w-[420px]">
          <div className="ant-card p-8 shadow-sm">
            <div className="mb-7">
              <h2 className="text-[21px] font-bold text-black/88">账号登录</h2>
              <p className="mt-1.5 text-[13px] text-black/50">欢迎登录企业多租户管理平台</p>
            </div>

            {(formErr || authExpiredMessage) && (
              <div
                role="alert"
                className="mb-4 rounded-[6px] border border-[#ffccc7] bg-[#fff2f0] px-3.5 py-2.5 text-[12.5px] text-[#cf1322]"
              >
                {formErr || authExpiredMessage}
              </div>
            )}

            <form onSubmit={handleSubmit} className="space-y-4">
              <div>
                <label
                  className="tian-required mb-1.5 block text-[13px] font-medium text-black/80"
                  htmlFor="lp-user"
                >
                  用户名
                </label>
                <div className="relative">
                  <User className="pointer-events-none absolute top-2.5 left-3 h-4 w-4 text-black/35" />
                  <input
                    id="lp-user"
                    type="text"
                    required
                    autoFocus
                    autoComplete="username"
                    value={username}
                    onChange={(e) => setUsername(e.target.value)}
                    placeholder="请输入用户名"
                    className="ant-input h-10 w-full pr-3 pl-9 text-[13.5px]"
                  />
                </div>
              </div>

              <div>
                <label
                  className="tian-required mb-1.5 block text-[13px] font-medium text-black/80"
                  htmlFor="lp-pass"
                >
                  密码
                </label>
                <div className="relative">
                  <Lock className="pointer-events-none absolute top-2.5 left-3 h-4 w-4 text-black/35" />
                  <input
                    id="lp-pass"
                    type="password"
                    required
                    autoComplete="current-password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="请输入登录密码"
                    className="ant-input h-10 w-full pr-3 pl-9 text-[13.5px]"
                  />
                </div>
              </div>

              <div className="pt-2">
                <Button type="submit" variant="primary" size="lg" block loading={authLoading}>
                  {authLoading ? '登录中…' : '登 录'}
                </Button>
              </div>
            </form>
          </div>
        </div>
      </div>
    </div>
  );
};
