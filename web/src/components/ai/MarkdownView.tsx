import React, { useState } from 'react';
import { Check, Copy } from 'lucide-react';
import { AiChartBlock, parseChartSpec } from './AiChartBlock';

/**
 * 富文本级安全 Markdown 渲染器（纯 React JSX，零 dangerouslySetInnerHTML，天然防 XSS）。
 *
 * 支持完整常用 GFM 语法：
 * - 标题（H1~H4）
 * - GFM 表格（含表头、斑马纹、对齐方式、横向滚动）
 * - 代码块（语言标签 + 一键复制按钮）
 * - 引用块（Blockquote）
 * - 无序列表 / 有序列表 / 任务清单（- [x] / - [ ]）
 * - 行内：粗体、斜体、删除线、行内代码、安全外链（仅允许 http/https/mailto）
 * - 水平分隔线
 */

const INLINE_TOKEN_RE =
  /(`[^`]+`|\*\*[^*]+\*\*|~~[^~]+~~|\[[^\]]+\]\([^)\s]+\)|(?<!\*)\*(?!\s)[^*]+?(?<!\s)\*(?!\*))/g;

function isSafeHref(url: string): boolean {
  const low = url.trim().toLowerCase();
  return low.startsWith('https://') || low.startsWith('http://') || low.startsWith('mailto:') || low.startsWith('/');
}

function renderInline(text: string): React.ReactNode[] {
  const parts = text.split(INLINE_TOKEN_RE);
  return parts.map((part, idx) => {
    if (!part) return null;
    if (part.startsWith('`') && part.endsWith('`') && part.length >= 2) {
      return (
        <code
          key={idx}
          className="mx-0.5 rounded-md border border-slate-200/80 bg-slate-100 px-1.5 py-0.5 font-mono text-[11.5px] font-medium text-[#c41d7f]"
        >
          {part.slice(1, -1)}
        </code>
      );
    }
    if (part.startsWith('**') && part.endsWith('**') && part.length >= 4) {
      return (
        <strong key={idx} className="font-semibold text-slate-950">
          {renderInline(part.slice(2, -2))}
        </strong>
      );
    }
    if (part.startsWith('~~') && part.endsWith('~~') && part.length >= 4) {
      return (
        <del key={idx} className="text-slate-400 line-through">
          {part.slice(2, -2)}
        </del>
      );
    }
    if (part.startsWith('*') && part.endsWith('*') && part.length >= 3) {
      return (
        <em key={idx} className="italic text-slate-700">
          {part.slice(1, -1)}
        </em>
      );
    }
    const linkMatch = part.match(/^\[([^\]]+)\]\(([^)\s]+)\)$/);
    if (linkMatch) {
      const [, label, href] = linkMatch;
      if (isSafeHref(href)) {
        return (
          <a
            key={idx}
            href={href}
            target="_blank"
            rel="noopener noreferrer"
            className="font-medium text-[#1677ff] underline decoration-blue-300 underline-offset-2 hover:text-blue-700"
          >
            {label}
          </a>
        );
      }
      return <React.Fragment key={idx}>{label}</React.Fragment>;
    }
    return <React.Fragment key={idx}>{part}</React.Fragment>;
  });
}

function splitTableRow(row: string): string[] {
  const trimmed = row.trim().replace(/^\|/, '').replace(/\|$/, '');
  return trimmed.split('|').map((c) => c.trim());
}

function isTableSeparator(line: string): boolean {
  const trimmed = line.trim();
  if (!trimmed.includes('|') && !trimmed.includes('-')) return false;
  const cells = splitTableRow(trimmed);
  return cells.length >= 1 && cells.every((c) => /^:?-{2,}:?$/.test(c));
}

function parseAlignments(sepLine: string): Array<'left' | 'center' | 'right'> {
  return splitTableRow(sepLine).map((c) => {
    if (c.startsWith(':') && c.endsWith(':')) return 'center';
    if (c.endsWith(':')) return 'right';
    return 'left';
  });
}

const CodeBlock: React.FC<{ lang: string; code: string }> = ({ lang, code }) => {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
    }
  };

  return (
    <div className="my-2.5 overflow-hidden rounded-lg border border-slate-800 bg-slate-950 shadow-sm">
      <div className="flex items-center justify-between border-b border-slate-800/90 bg-slate-900/90 px-3 py-1.5">
        <span className="font-mono text-[10px] font-medium uppercase tracking-wide text-slate-400">
          {lang || 'code'}
        </span>
        <button
          type="button"
          onClick={() => void handleCopy()}
          className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] text-slate-300 transition hover:bg-slate-800 hover:text-white"
        >
          {copied ? (
            <>
              <Check className="h-3 w-3 text-emerald-400" />
              已复制
            </>
          ) : (
            <>
              <Copy className="h-3 w-3" />
              复制
            </>
          )}
        </button>
      </div>
      <pre className="overflow-x-auto p-3.5 font-mono text-[12px] leading-relaxed text-slate-100">
        <code>{code}</code>
      </pre>
    </div>
  );
};

export const MarkdownView: React.FC<{ content: string }> = ({ content }) => {
  if (!content) return null;

  const blocks: React.ReactNode[] = [];
  const lines = content.replace(/\r\n/g, '\n').split('\n');
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    // 1. Fenced 代码块 ```lang ... ```（其中 ```chart 自动渲染为交互式趋势图）
    if (trimmed.startsWith('```')) {
      const lang = trimmed.slice(3).trim();
      const codeLines: string[] = [];
      i += 1;
      let closed = false;
      while (i < lines.length) {
        if (lines[i].trim().startsWith('```')) {
          closed = true;
          i += 1;
          break;
        }
        codeLines.push(lines[i]);
        i += 1;
      }
      const rawCode = codeLines.join('\n');
      if (lang.toLowerCase() === 'chart') {
        const spec = parseChartSpec(rawCode);
        if (spec) {
          blocks.push(<AiChartBlock key={`chart-${i}`} spec={spec} />);
        } else if (!closed) {
          blocks.push(
            <div
              key={`chart-loading-${i}`}
              className="my-2.5 flex h-[120px] items-center justify-center rounded-xl border border-dashed border-blue-200 bg-blue-50/40 text-xs text-[#1677ff]"
            >
              图表数据生成中…
            </div>
          );
        } else {
          blocks.push(<CodeBlock key={`code-${i}`} lang={lang} code={rawCode} />);
        }
        continue;
      }
      blocks.push(<CodeBlock key={`code-${i}`} lang={lang} code={rawCode} />);
      continue;
    }

    // 2. GFM 表格（表头行 + 分隔行 |---|）
    if (trimmed.includes('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
      const headers = splitTableRow(line);
      const aligns = parseAlignments(lines[i + 1]);
      i += 2;
      const bodyRows: string[][] = [];
      while (i < lines.length && lines[i].trim().includes('|') && lines[i].trim() !== '') {
        bodyRows.push(splitTableRow(lines[i]));
        i += 1;
      }
      blocks.push(
        <div
          key={`tbl-${i}`}
          className="my-2.5 overflow-x-auto rounded-lg border border-slate-200 bg-white shadow-sm"
        >
          <table className="w-full min-w-[420px] border-collapse text-left text-[12px]">
            <thead>
              <tr className="border-b border-slate-200 bg-slate-50">
                {headers.map((h, ci) => (
                  <th
                    key={ci}
                    style={{ textAlign: aligns[ci] || 'left' }}
                    className="whitespace-nowrap px-3 py-2 font-semibold text-slate-700"
                  >
                    {renderInline(h)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {bodyRows.map((row, ri) => (
                <tr key={ri} className={ri % 2 === 1 ? 'bg-slate-50/40' : 'bg-white'}>
                  {headers.map((_, ci) => (
                    <td
                      key={ci}
                      style={{ textAlign: aligns[ci] || 'left' }}
                      className="px-3 py-2 align-top text-slate-700"
                    >
                      {renderInline(row[ci] ?? '')}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
      continue;
    }

    // 3. 引用块 > ...
    if (trimmed.startsWith('>')) {
      const quoteLines: string[] = [];
      while (i < lines.length && lines[i].trim().startsWith('>')) {
        quoteLines.push(lines[i].trim().replace(/^>\s?/, ''));
        i += 1;
      }
      blocks.push(
        <blockquote
          key={`bq-${i}`}
          className="my-2 rounded-r-md border-l-4 border-[#1677ff] bg-blue-50/50 px-3.5 py-2 text-[12.5px] leading-relaxed text-slate-700"
        >
          {quoteLines.map((ql, qi) => (
            <p key={qi} className={qi > 0 ? 'mt-1' : ''}>
              {renderInline(ql)}
            </p>
          ))}
        </blockquote>
      );
      continue;
    }

    // 4. 标题 # ~ ####
    const headingMatch = line.match(/^(#{1,4})\s+(.+)$/);
    if (headingMatch) {
      const level = headingMatch[1].length;
      const cls =
        level === 1
          ? 'mt-3.5 mb-2 border-b border-slate-200 pb-1 text-[15px] font-bold text-slate-950'
          : level === 2
            ? 'mt-3 mb-1.5 text-[14px] font-bold text-slate-900'
            : level === 3
              ? 'mt-2.5 mb-1 text-[13px] font-semibold text-slate-900'
              : 'mt-2 mb-1 text-[12.5px] font-semibold text-slate-800';
      blocks.push(
        <div key={`h-${i}`} className={cls}>
          {renderInline(headingMatch[2])}
        </div>
      );
      i += 1;
      continue;
    }

    // 5. 列表 / 任务清单
    if (/^\s*([-*]|\d+\.)\s+/.test(line)) {
      const items: Array<{ text: string; checked?: boolean }> = [];
      const ordered = /^\s*\d+\.\s+/.test(line);
      while (i < lines.length && /^\s*([-*]|\d+\.)\s+/.test(lines[i])) {
        const rawItem = lines[i].replace(/^\s*([-*]|\d+\.)\s+/, '');
        const taskMatch = rawItem.match(/^\[( |x|X)\]\s+(.*)$/);
        if (taskMatch) {
          items.push({ text: taskMatch[2], checked: taskMatch[1].toLowerCase() === 'x' });
        } else {
          items.push({ text: rawItem });
        }
        i += 1;
      }
      const ListTag = ordered ? 'ol' : 'ul';
      const hasTask = items.some((it) => it.checked !== undefined);
      blocks.push(
        <ListTag
          key={`list-${i}`}
          className={`my-1.5 space-y-1 ${hasTask ? 'list-none pl-1' : `pl-5 ${ordered ? 'list-decimal' : 'list-disc'}`}`}
        >
          {items.map((it, idx) => (
            <li key={idx} className="leading-[1.65] text-slate-800">
              {it.checked !== undefined ? (
                <label className="inline-flex items-start gap-2">
                  <input
                    type="checkbox"
                    checked={it.checked}
                    readOnly
                    className="mt-1 h-3.5 w-3.5 rounded accent-[#1677ff]"
                  />
                  <span className={it.checked ? 'text-slate-500 line-through' : ''}>
                    {renderInline(it.text)}
                  </span>
                </label>
              ) : (
                renderInline(it.text)
              )}
            </li>
          ))}
        </ListTag>
      );
      continue;
    }

    // 6. 分隔线
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      blocks.push(<hr key={`hr-${i}`} className="my-3 border-slate-200" />);
      i += 1;
      continue;
    }

    if (!trimmed) {
      i += 1;
      continue;
    }

    // 7. 普通段落（合并连续非特殊行，保留换行）
    const paraLines: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() !== '' &&
      !lines[i].trim().startsWith('```') &&
      !lines[i].trim().startsWith('>') &&
      !/^(#{1,4})\s+/.test(lines[i]) &&
      !/^\s*([-*]|\d+\.)\s+/.test(lines[i]) &&
      !/^(-{3,}|\*{3,}|_{3,})$/.test(lines[i].trim()) &&
      !(lines[i].trim().includes('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1]))
    ) {
      paraLines.push(lines[i]);
      i += 1;
    }
    blocks.push(
      <p key={`p-${i}`} className="my-1.5 leading-[1.7] text-slate-800">
        {paraLines.map((pl, pi) => (
          <React.Fragment key={pi}>
            {pi > 0 && <br />}
            {renderInline(pl)}
          </React.Fragment>
        ))}
      </p>
    );
  }

  return <div className="space-y-0.5 break-words text-[12.5px] leading-[1.7] text-slate-800">{blocks}</div>;
};
