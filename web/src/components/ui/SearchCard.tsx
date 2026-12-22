import React, { useState } from 'react';
import { ChevronDown, ChevronUp, RotateCcw, Search } from 'lucide-react';
import { Button } from './Button';

interface SearchCardProps {
  onSearch?: () => void;
  onReset?: () => void;
  children: React.ReactNode;
  extraFilters?: React.ReactNode;
  searchLabel?: string;
  className?: string;
}

/**
 * Classic RuoYi-Vue / JeecgBoot horizontal Search Card with Search/Reset/Expand controls.
 */
export const SearchCard: React.FC<SearchCardProps> = ({
  onSearch,
  onReset,
  children,
  extraFilters,
  searchLabel = '查询',
  className = '',
}) => {
  const [expanded, setExpanded] = useState(false);

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        onSearch?.();
      }}
      className={`ant-card px-4 py-3.5 ${className}`}
    >
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2.5">
        {children}
        {expanded && extraFilters}

        <div className="ml-auto flex items-center gap-2">
          {onSearch && (
            <Button type="submit" variant="primary" size="md" icon={<Search className="h-3.5 w-3.5" />}>
              {searchLabel}
            </Button>
          )}
          {onReset && (
            <Button variant="default" size="md" icon={<RotateCcw className="h-3.5 w-3.5" />} onClick={onReset}>
              重置
            </Button>
          )}
          {extraFilters && (
            <Button
              variant="link"
              size="sm"
              onClick={() => setExpanded((v) => !v)}
            >
              {expanded ? (
                <>
                  收起 <ChevronUp className="h-3.5 w-3.5" />
                </>
              ) : (
                <>
                  展开 <ChevronDown className="h-3.5 w-3.5" />
                </>
              )}
            </Button>
          )}
        </div>
      </div>
    </form>
  );
};
