import React from 'react';

export type TagTone =
  | 'blue'
  | 'green'
  | 'gold'
  | 'orange'
  | 'red'
  | 'purple'
  | 'cyan'
  | 'default';

const TONE_STYLES: Record<TagTone, string> = {
  blue: 'bg-[#e6f4ff] text-[#0958d9] border-[#91caff]',
  green: 'bg-[#f6ffed] text-[#389e0d] border-[#b7eb8f]',
  gold: 'bg-[#fffbe6] text-[#d48806] border-[#ffe58f]',
  orange: 'bg-[#fff7e6] text-[#d46b08] border-[#ffd591]',
  red: 'bg-[#fff2f0] text-[#cf1322] border-[#ffccc7]',
  purple: 'bg-[#f9f0ff] text-[#531dab] border-[#d3adf7]',
  cyan: 'bg-[#e6fffb] text-[#08979c] border-[#87e8de]',
  default: 'bg-[#fafafa] text-[#595959] border-[#d9d9d9]',
};

interface StatusTagProps {
  tone?: TagTone;
  children: React.ReactNode;
  className?: string;
  dot?: boolean;
  mono?: boolean;
}

const DOT_COLORS: Record<TagTone, string> = {
  blue: 'bg-[#1677ff]',
  green: 'bg-[#52c41a]',
  gold: 'bg-[#faad14]',
  orange: 'bg-[#fa8c16]',
  red: 'bg-[#ff4d4f]',
  purple: 'bg-[#722ed1]',
  cyan: 'bg-[#13c2c2]',
  default: 'bg-[#8c8c8c]',
};

export const StatusTag: React.FC<StatusTagProps> = ({
  tone = 'default',
  children,
  className = '',
  dot = false,
  mono = false,
}) => (
  <span
    className={`inline-flex items-center gap-1.5 rounded-[4px] border px-2 py-0.5 text-[12px] leading-[18px] whitespace-nowrap ${
      TONE_STYLES[tone]
    } ${mono ? 'font-mono text-[11px]' : ''} ${className}`}
  >
    {dot && <span className={`h-1.5 w-1.5 rounded-full ${DOT_COLORS[tone]}`} />}
    {children}
  </span>
);
