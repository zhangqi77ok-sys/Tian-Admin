import React, { useEffect, useRef, useState } from 'react';
import { Activity, AlertCircle, CheckCircle2, X } from 'lucide-react';
import { useApp } from '../context/AppContext';

function translateErrorTitle(status: number, reason: string): string {
  const lower = reason.toLowerCase();
  if (
    status === 401 ||
    lower.includes('access token') ||
    lower.includes('token has expired') ||
    lower.includes('jwt') ||
    lower.includes('unauthorized')
  ) {
    return '登录状态已过期';
  }
  if (
    lower.includes('sod') ||
    lower.includes('conflict') ||
    lower.includes('self-approve') ||
    lower.includes('互斥') ||
    lower.includes('分离')
  ) {
    return '互斥规则拦截';
  }
  if (
    lower.includes('cert') ||
    lower.includes('资质') ||
    lower.includes('abac')
  ) {
    return '资质校验未通过';
  }
  if (
    lower.includes('cross') ||
    lower.includes('cross-tenant') ||
    lower.includes('subtree') ||
    lower.includes('跨')
  ) {
    return '跨单位访问已拦截';
  }
  if (status === 403) return '权限不足';
  if (status === 404) return '资源不存在';
  if (status === 409) return '状态冲突，请刷新后重试';
  if (status === 400) return '请求参数或业务校验未通过';
  return '操作失败';
}

function translateReason(status: number, reason: string): string {
  const lower = reason.toLowerCase();
  if (status === 401 || lower.includes('access token') || lower.includes('token has expired')) {
    return '请重新登录后继续操作';
  }
  return reason;
}

/**
 * Compact floating top-right toast notifications (Ant Design message/notification style).
 * Auto-dismisses after 4.5s and never pushes down page layout.
 */
export const GlobalErrorBanner: React.FC = () => {
  const { errorQueue, dismissError, inspectTrace, successToast, dismissSuccess } = useApp();
  const [now, setNow] = useState(Date.now());
  const hostRef = useRef<HTMLDivElement | null>(null);
  const hasToasts = errorQueue.length > 0 || Boolean(successToast);

  // Promote toast container to the browser Top Layer via Popover API
  // so it always renders ABOVE open native <dialog>.showModal() modals.
  useEffect(() => {
    const el = hostRef.current as (HTMLDivElement & { showPopover?: () => void; hidePopover?: () => void }) | null;
    if (!el || typeof el.showPopover !== 'function') return;
    if (hasToasts) {
      try {
        if (el.matches(':popover-open')) {
          el.hidePopover?.();
        }
        el.showPopover();
      } catch {
        // ignore if unsupported or already open
      }
    } else {
      try {
        if (el.matches(':popover-open')) {
          el.hidePopover?.();
        }
      } catch {
        // ignore
      }
    }
  }, [hasToasts, errorQueue.length, successToast?.id]);

  // Auto-dismiss error toasts after 4.5s
  useEffect(() => {
    if (errorQueue.length === 0) return;
    const timers = errorQueue.map((err) => {
      const remaining = Math.max(0, 4500 - (Date.now() - err.timestamp));
      return window.setTimeout(() => dismissError(err.id), remaining);
    });
    return () => {
      for (const t of timers) window.clearTimeout(t);
    };
  }, [errorQueue, dismissError, now]);

  useEffect(() => {
    if (errorQueue.length > 0) setNow(Date.now());
  }, [errorQueue.length]);

  if (!hasToasts) {
    return null;
  }

  return (
    <div
      ref={hostRef}
      popover="manual"
      aria-live="polite"
      className="pointer-events-none fixed inset-auto top-14 right-4 m-0 flex w-[min(92vw,340px)] flex-col gap-2 border-0 bg-transparent p-0 z-[9999]"
    >
      {successToast && (
        <div
          role="status"
          className="tian-pop-in pointer-events-auto flex items-start gap-2.5 rounded-[8px] border border-[#b7eb8f] bg-white px-3.5 py-2.5 text-[12.5px] text-black/85 shadow-lg"
        >
          <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#52c41a]" />
          <div className="min-w-0 flex-1">
            <div className="leading-snug font-medium text-[#135200]">{successToast.message}</div>
          </div>
          <button
            type="button"
            onClick={dismissSuccess}
            aria-label="关闭提示"
            className="rounded p-0.5 text-black/35 hover:bg-black/5 hover:text-black/75"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {errorQueue.slice(0, 3).map((err) => {
        const title = translateErrorTitle(err.status, err.reason);
        const detail = translateReason(err.status, err.reason);
        return (
          <div
            key={err.id}
            role="alert"
            className="tian-pop-in pointer-events-auto flex items-start gap-2.5 rounded-[8px] border border-[#ffccc7] bg-white px-3.5 py-2.5 text-[12.5px] shadow-lg"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-[#ff4d4f]" />
            <div className="min-w-0 flex-1">
              <div className="font-semibold text-black/88">{title}</div>
              <div className="mt-0.5 line-clamp-2 text-[12px] leading-snug text-black/60">
                {detail}
              </div>
              <button
                type="button"
                onClick={() => {
                  dismissError(err.id);
                  inspectTrace(err.traceId);
                }}
                className="brand-text mt-1.5 inline-flex items-center gap-1 text-[11.5px] font-medium hover:underline"
              >
                <Activity className="h-3 w-3" />
                排查链路
              </button>
            </div>
            <button
              type="button"
              onClick={() => dismissError(err.id)}
              aria-label="关闭提示"
              className="rounded p-0.5 text-black/35 hover:bg-black/5 hover:text-black/75"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        );
      })}
    </div>
  );
};
