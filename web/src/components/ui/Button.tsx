import React from 'react';
import { Loader2 } from 'lucide-react';

export type ButtonVariant =
  | 'primary'
  | 'default'
  | 'success'
  | 'warning'
  | 'danger'
  | 'ghost'
  | 'link'
  | 'link-success'
  | 'link-warning'
  | 'link-danger';

export type ButtonSize = 'xs' | 'sm' | 'md' | 'lg';

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  loading?: boolean;
  icon?: React.ReactNode;
  block?: boolean;
}

const VARIANT_CLASSES: Record<ButtonVariant, string> = {
  primary:
    'border border-[var(--brand-primary)] bg-[var(--brand-primary)] text-white shadow-[0_2px_0_rgba(22,119,255,0.16)] hover:border-[var(--brand-primary-hover)] hover:bg-[var(--brand-primary-hover)] hover:shadow-[0_4px_12px_rgba(22,119,255,0.3)] active:bg-[var(--brand-primary-active)]',
  default:
    'border border-[#d9d9d9] bg-white text-black/82 shadow-[0_1px_2px_rgba(0,0,0,0.03)] hover:border-[var(--brand-primary)] hover:text-[var(--brand-primary)] hover:bg-[var(--brand-primary-soft)]/35 active:bg-[var(--brand-primary-soft)]',
  success:
    'border border-[#b7eb8f] bg-[#f6ffed] text-[#389e0d] hover:bg-[#e8f8dc] hover:border-[#73d13d]',
  warning:
    'border border-[#ffd591] bg-[#fff7e6] text-[#d46b08] hover:bg-[#ffecc7] hover:border-[#ffa940]',
  danger:
    'border border-[#ffccc7] bg-[#fff2f0] text-[#cf1322] hover:bg-[#ffebe8] hover:border-[#ff7875]',
  ghost:
    'border border-transparent bg-transparent text-black/72 hover:bg-black/5 hover:text-black/90',
  link:
    'border border-transparent bg-transparent text-[var(--brand-primary)] hover:text-[var(--brand-primary-hover)] hover:underline',
  'link-success':
    'border border-transparent bg-transparent text-[#389e0d] hover:underline hover:opacity-85',
  'link-warning':
    'border border-transparent bg-transparent text-[#d46b08] hover:underline hover:opacity-85',
  'link-danger':
    'border border-transparent bg-transparent text-[#cf1322] hover:underline hover:opacity-85',
};

const SIZE_CLASSES: Record<ButtonSize, string> = {
  xs: 'h-6 px-2 text-xs gap-1 rounded-[4px]',
  sm: 'h-7 px-2.5 text-xs gap-1 rounded-[5px]',
  md: 'h-8 px-3.5 text-[13px] gap-1.5 rounded-[6px]',
  lg: 'h-10 px-5 text-sm gap-2 rounded-[6px]',
};

const LINK_SIZE_CLASSES: Record<ButtonSize, string> = {
  xs: 'p-0 text-xs gap-0.5 rounded-[3px]',
  sm: 'p-0 text-xs gap-1 rounded-[3px]',
  md: 'p-0 text-[13px] gap-1 rounded-[3px]',
  lg: 'p-0 text-sm gap-1.5 rounded-[3px]',
};

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  (
    {
      variant = 'default',
      size = 'sm',
      loading = false,
      icon,
      block = false,
      type = 'button',
      disabled,
      className = '',
      children,
      ...rest
    },
    ref
  ) => {
    const isLink = variant.startsWith('link');
    const isDisabled = Boolean(disabled || loading);

    return (
      <button
        ref={ref}
        type={type}
        disabled={isDisabled}
        className={[
          'inline-flex shrink-0 cursor-pointer items-center justify-center whitespace-nowrap font-medium',
          'transition-all duration-150 ease-out select-none',
          'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--tian-primary)]/30',
          'active:scale-[0.97] active:translate-y-[0.5px]',
          'disabled:cursor-not-allowed disabled:opacity-50 disabled:shadow-none disabled:active:scale-100 disabled:active:translate-y-0',
          isLink ? LINK_SIZE_CLASSES[size] : SIZE_CLASSES[size],
          VARIANT_CLASSES[variant],
          block ? 'w-full' : '',
          className,
        ]
          .filter(Boolean)
          .join(' ')}
        {...rest}
      >
        {loading ? (
          <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" />
        ) : icon ? (
          <span className="inline-flex shrink-0 items-center">{icon}</span>
        ) : null}
        {children}
      </button>
    );
  }
);

Button.displayName = 'Button';
