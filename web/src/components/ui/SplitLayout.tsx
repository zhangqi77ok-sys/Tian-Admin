import React from 'react';

interface SplitLayoutProps {
  left: React.ReactNode;
  right: React.ReactNode;
  leftWidthClass?: string;
}

/**
 * Signature JeecgBoot / RuoYi-Vue Left-Tree + Right-CRUD Split Layout.
 */
export const SplitLayout: React.FC<SplitLayoutProps> = ({
  left,
  right,
  leftWidthClass = 'lg:w-[290px] xl:w-[310px]',
}) => (
  <div className="flex flex-col gap-3.5 lg:flex-row lg:items-start">
    <div className={`w-full shrink-0 ${leftWidthClass}`}>{left}</div>
    <div className="min-w-0 flex-1 space-y-3.5">{right}</div>
  </div>
);
