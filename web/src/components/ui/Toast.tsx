import React, { useEffect, useRef, useState } from 'react';
import { AlertCircle, CheckCircle2, Info, X } from 'lucide-react';

export type ToastKind = 'success' | 'error' | 'info';

interface ToastItem {
  id: string;
  kind: ToastKind;
  message: string;
}

type Listener = (items: ToastItem[]) => void;

let items: ToastItem[] = [];
const listeners = new Set<Listener>();

function emit() {
  for (const fn of listeners) {
    fn([...items]);
  }
}

function pushToast(kind: ToastKind, message: string, durationMs = 3200) {
  const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
  items = [...items.slice(-4), { id, kind, message }];
  emit();
  window.setTimeout(() => {
    dismissToast(id);
  }, durationMs);
}

export function dismissToast(id: string) {
  items = items.filter((t) => t.id !== id);
  emit();
}

export const toast = {
  success: (msg: string) => pushToast('success', msg),
  error: (msg: string) => pushToast('error', msg, 4800),
  info: (msg: string) => pushToast('info', msg),
};

export const ToastViewport: React.FC = () => {
  const [list, setList] = useState<ToastItem[]>([]);
  const popRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    listeners.add(setList);
    return () => {
      listeners.delete(setList);
    };
  }, []);

  useEffect(() => {
    const el = popRef.current as (HTMLDivElement & { showPopover?: () => void; hidePopover?: () => void }) | null;
    if (!el) return;
    try {
      if (list.length > 0 && !el.matches(':popover-open')) {
        el.showPopover?.();
      } else if (list.length === 0 && el.matches(':popover-open')) {
        el.hidePopover?.();
      }
    } catch {
      // Fallback for browsers without Popover API
    }
  }, [list.length]);

  return (
    <div
      ref={popRef}
      popover="manual"
      aria-live="polite"
      className="pointer-events-none fixed top-4 right-4 left-auto bottom-auto m-0 flex w-88 max-w-[calc(100vw-2rem)] flex-col gap-2 border-0 bg-transparent p-0"
    >
      {list.map((t) => (
        <div
          key={t.id}
          className="tian-pop-in pointer-events-auto flex items-start gap-2.5 rounded-lg border border-slate-200/90 bg-white/96 px-3.5 py-2.5 text-[13px] text-slate-800 shadow-[0_10px_28px_-6px_rgba(15,23,42,0.16)] backdrop-blur-md"
        >
          {t.kind === 'success' && <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-500" />}
          {t.kind === 'error' && <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-500" />}
          {t.kind === 'info' && <Info className="mt-0.5 h-4 w-4 shrink-0 text-blue-500" />}
          <span className="flex-1 leading-snug">{t.message}</span>
          <button
            type="button"
            aria-label="关闭提示"
            onClick={() => dismissToast(t.id)}
            className="rounded p-0.5 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      ))}
    </div>
  );
};
