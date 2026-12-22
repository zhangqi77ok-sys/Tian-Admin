import React, { useRef, useState } from 'react';
import { Eye, FileText, Trash2, Upload } from 'lucide-react';
import { useApp } from '../../context/AppContext';
import { apiClient } from '../../lib/apiClient';
import { Button } from './Button';
import { StatusTag } from './StatusTag';

export interface UploadedFileItem {
  id: string;
  original_name: string;
  content_type: string;
  size_bytes: number;
  url: string;
  provider_type: string;
  storage_config_name?: string;
}

interface FileUploadWidgetProps {
  bizType: 'USER_AVATAR' | 'USER_ATTACHMENT' | 'QUAL_ATTACHMENT' | 'GENERAL';
  bizId?: string;
  tenantId?: string;
  accept?: string;
  multiple?: boolean;
  label?: string;
  value: UploadedFileItem[];
  onChange: (next: UploadedFileItem[]) => void;
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function isImageType(ct: string, name: string): boolean {
  return ct.startsWith('image/') || /\.(png|jpe?g|gif|webp|bmp|svg)$/i.test(name);
}

export const FileUploadWidget: React.FC<FileUploadWidgetProps> = ({
  bizType,
  bizId,
  tenantId,
  accept = 'image/*,.pdf,.doc,.docx,.xls,.xlsx',
  multiple = true,
  label = '上传图片 / 附件',
  value,
  onChange,
}) => {
  const { notifySuccess } = useApp();
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [uploading, setUploading] = useState(false);

  const handleFiles = async (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0) return;
    setUploading(true);
    try {
      const uploaded: UploadedFileItem[] = [];
      for (const file of Array.from(fileList)) {
        const fd = new FormData();
        fd.append('file', file);
        fd.append('biz_type', bizType);
        if (bizId) fd.append('biz_id', bizId);
        if (tenantId) fd.append('tenant_id', tenantId);
        const res = await apiClient.post<UploadedFileItem>('/iam-api/api/v1/files/upload', fd, {
          operationName: 'POST /api/v1/files/upload',
        });
        uploaded.push(res.data);
      }
      const next = multiple ? [...value, ...uploaded] : uploaded.slice(0, 1);
      onChange(next);
      notifySuccess(`已上传 ${uploaded.length} 个文件（${uploaded[0].provider_type}）`);
    } finally {
      setUploading(false);
      if (inputRef.current) inputRef.current.value = '';
    }
  };

  const handleRemove = async (item: UploadedFileItem) => {
    try {
      await apiClient.delete(`/iam-api/api/v1/files/${encodeURIComponent(item.id)}`, {
        silentError: true,
        operationName: 'DELETE /api/v1/files/{id}',
      });
    } catch {
      // still detach from UI list
    }
    onChange(value.filter((f) => f.id !== item.id));
  };

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2">
        <input
          ref={inputRef}
          type="file"
          className="hidden"
          accept={accept}
          multiple={multiple}
          onChange={(e) => void handleFiles(e.target.files)}
        />
        <Button
          variant="default"
          size="sm"
          loading={uploading}
          icon={<Upload className="h-3.5 w-3.5" />}
          onClick={() => inputRef.current?.click()}
        >
          {label}
        </Button>
        <span className="text-[11px] text-black/45">单文件 ≤ 20MB，自动路由至当前默认存储渠道</span>
      </div>

      {value.length > 0 && (
        <div className="space-y-1.5">
          {value.map((item) => {
            const img = isImageType(item.content_type || '', item.original_name);
            return (
              <div
                key={item.id}
                className="flex items-center justify-between gap-2 rounded-lg border border-[#eef0f4] bg-[#fafbfc] px-2.5 py-1.5"
              >
                <div className="flex min-w-0 items-center gap-2.5">
                  {img ? (
                    <img
                      src={item.url}
                      alt={item.original_name}
                      className="h-9 w-9 shrink-0 rounded border border-black/10 object-cover"
                    />
                  ) : (
                    <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded border border-black/10 bg-white">
                      <FileText className="h-4 w-4 text-black/50" />
                    </div>
                  )}
                  <div className="min-w-0">
                    <div className="truncate text-xs font-medium text-black/85">
                      {item.original_name}
                    </div>
                    <div className="mt-0.5 flex items-center gap-1.5 text-[10px] text-black/45">
                      <span>{formatSize(item.size_bytes)}</span>
                      <StatusTag tone={item.provider_type === 'LOCAL' ? 'default' : 'blue'}>
                        {item.provider_type}
                      </StatusTag>
                    </div>
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-1">
                  <a
                    href={item.url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex h-6 w-6 items-center justify-center rounded text-black/50 hover:bg-black/5 hover:text-[var(--brand-primary)]"
                    title="预览/下载"
                  >
                    <Eye className="h-3.5 w-3.5" />
                  </a>
                  <button
                    type="button"
                    className="inline-flex h-6 w-6 items-center justify-center rounded text-black/45 hover:bg-red-50 hover:text-red-600"
                    title="删除"
                    onClick={() => void handleRemove(item)}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};
