import React, { useCallback, useEffect, useState } from 'react';
import {
  CheckCircle2,
  Edit3,
  Eye,
  HardDrive,
  Plus,
  ShieldCheck,
  Star,
  Trash2,
} from 'lucide-react';
import { ModalDialog } from '../components/ModalDialog';
import { Button } from '../components/ui/Button';
import { ProTable, type ProColumn } from '../components/ui/ProTable';
import { StatusTag } from '../components/ui/StatusTag';
import { useApp } from '../context/AppContext';
import { apiClient } from '../lib/apiClient';

interface StorageConfigOut {
  id: string;
  code: string;
  name: string;
  provider_type: 'LOCAL' | 'RUSTFS' | 'MINIO' | 'S3' | 'ALIYUN_OSS' | 'TENCENT_COS';
  endpoint: string | null;
  region: string | null;
  bucket: string | null;
  base_prefix: string;
  access_key: string | null;
  has_secret_key: boolean;
  custom_domain: string | null;
  config_json: Record<string, unknown>;
  is_default: boolean;
  is_enabled: boolean;
  remark: string | null;
  file_count: number;
}

interface StoredFileOut {
  id: string;
  storage_config_name: string;
  provider_type: string;
  biz_type: string;
  biz_id: string | null;
  original_name: string;
  content_type: string;
  size_bytes: number;
  url: string;
  created_at: string;
}

const PROVIDER_META: Record<string, { label: string; tone: 'default' | 'blue' | 'green' | 'orange' }> = {
  LOCAL: { label: '本地磁盘', tone: 'default' },
  RUSTFS: { label: 'RustFS', tone: 'green' },
  MINIO: { label: 'MinIO', tone: 'blue' },
  S3: { label: 'AWS S3', tone: 'orange' },
  ALIYUN_OSS: { label: '阿里云 OSS', tone: 'green' },
  TENCENT_COS: { label: '腾讯云 COS', tone: 'blue' },
};

export const StorageConfigPage: React.FC = () => {
  const { notifySuccess } = useApp();
  const [subTab, setSubTab] = useState<'configs' | 'files'>('configs');
  const [configs, setConfigs] = useState<StorageConfigOut[]>([]);
  const [files, setFiles] = useState<StoredFileOut[]>([]);
  const [loading, setLoading] = useState(false);

  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<StorageConfigOut | null>(null);
  const [code, setCode] = useState('');
  const [name, setName] = useState('');
  const [providerType, setProviderType] = useState<StorageConfigOut['provider_type']>('RUSTFS');
  const [endpoint, setEndpoint] = useState('');
  const [region, setRegion] = useState('us-east-1');
  const [bucket, setBucket] = useState('');
  const [basePrefix, setBasePrefix] = useState('uploads');
  const [accessKey, setAccessKey] = useState('');
  const [secretKey, setSecretKey] = useState('');
  const [customDomain, setCustomDomain] = useState('');
  const [pathStyle, setPathStyle] = useState(true);
  const [isDefault, setIsDefault] = useState(false);
  const [isEnabled, setIsEnabled] = useState(true);
  const [remark, setRemark] = useState('');
  const [saving, setSaving] = useState(false);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [cRes, fRes] = await Promise.all([
        apiClient.get<StorageConfigOut[]>('/iam-api/api/v1/storage-configs'),
        apiClient.get<StoredFileOut[]>('/iam-api/api/v1/files?limit=200'),
      ]);
      setConfigs(cRes.data);
      setFiles(fRes.data);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const openCreate = () => {
    setEditing(null);
    setCode('');
    setName('');
    setProviderType('RUSTFS');
    setEndpoint('http://rustfs:9000');
    setRegion('us-east-1');
    setBucket('admin-files');
    setBasePrefix('uploads');
    setAccessKey('');
    setSecretKey('');
    setCustomDomain('');
    setPathStyle(true);
    setIsDefault(false);
    setIsEnabled(true);
    setRemark('');
    setModalOpen(true);
  };

  const openEdit = (c: StorageConfigOut) => {
    setEditing(c);
    setCode(c.code);
    setName(c.name);
    setProviderType(c.provider_type);
    setEndpoint(c.endpoint || '');
    setRegion(c.region || 'us-east-1');
    setBucket(c.bucket || '');
    setBasePrefix(c.base_prefix || 'uploads');
    setAccessKey(c.access_key || '');
    setSecretKey('');
    setCustomDomain(c.custom_domain || '');
    setPathStyle(Boolean(c.config_json?.path_style ?? c.provider_type === 'MINIO'));
    setIsDefault(c.is_default);
    setIsEnabled(c.is_enabled);
    setRemark(c.remark || '');
    setModalOpen(true);
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      const payload = {
        name: name.trim(),
        provider_type: providerType,
        endpoint: providerType === 'LOCAL' ? null : endpoint.trim() || null,
        region: providerType === 'LOCAL' ? null : region.trim() || null,
        bucket: providerType === 'LOCAL' ? null : bucket.trim() || null,
        base_prefix: basePrefix.trim() || 'uploads',
        access_key: providerType === 'LOCAL' ? null : accessKey.trim() || null,
        ...(secretKey.trim() ? { secret_key: secretKey.trim() } : {}),
        custom_domain: customDomain.trim() || null,
        config_json:
          providerType === 'LOCAL'
            ? { local_root: '/app/data/uploads' }
            : { path_style: pathStyle },
        is_enabled: isEnabled,
        remark: remark.trim() || null,
      };
      if (editing) {
        await apiClient.put(`/iam-api/api/v1/storage-configs/${editing.id}`, payload);
        notifySuccess(`已更新存储渠道「${name.trim()}」`);
      } else {
        await apiClient.post('/iam-api/api/v1/storage-configs', {
          code: code.trim(),
          is_default: isDefault,
          ...payload,
        });
        notifySuccess(`已新增存储渠道「${name.trim()}」`);
      }
      setModalOpen(false);
      await loadData();
    } finally {
      setSaving(false);
    }
  };

  const handleSetDefault = async (c: StorageConfigOut) => {
    await apiClient.post(`/iam-api/api/v1/storage-configs/${c.id}/set-default`);
    notifySuccess(`已切换默认上传渠道为「${c.name}」，历史文件仍通过原渠道正常展示`);
    await loadData();
  };

  const handleDelete = async (c: StorageConfigOut) => {
    if (!window.confirm(`确定删除存储渠道「${c.name}」吗？`)) return;
    await apiClient.delete(`/iam-api/api/v1/storage-configs/${c.id}`);
    notifySuccess(`已删除存储渠道「${c.name}」`);
    await loadData();
  };

  const cfgColumns: ProColumn<StorageConfigOut>[] = [
    {
      key: 'name',
      title: '渠道名称 / 编码',
      render: (r) => (
        <div className="flex items-center gap-2">
          <HardDrive className="h-4 w-4 text-[var(--brand-primary)]" />
          <div>
            <div className="flex items-center gap-1.5 font-medium text-black/88">
              {r.name}
              {r.is_default && <StatusTag tone="green">当前默认</StatusTag>}
            </div>
            <div className="font-mono text-[11px] text-black/45">{r.code}</div>
          </div>
        </div>
      ),
    },
    {
      key: 'provider',
      title: '存储类型',
      render: (r) => {
        const meta = PROVIDER_META[r.provider_type] || { label: r.provider_type, tone: 'default' };
        return <StatusTag tone={meta.tone}>{meta.label}</StatusTag>;
      },
    },
    {
      key: 'endpoint',
      title: 'Endpoint / Bucket',
      render: (r) =>
        r.provider_type === 'LOCAL' ? (
          <span className="font-mono text-[11px] text-black/60">/app/data/uploads</span>
        ) : (
          <div className="text-[11px]">
            <div className="font-mono text-black/75">{r.endpoint || '-'}</div>
            <div className="text-black/45">Bucket: {r.bucket || '-'}</div>
          </div>
        ),
    },
    {
      key: 'files',
      title: '关联历史文件',
      render: (r) => (
        <StatusTag tone={r.file_count > 0 ? 'blue' : 'default'}>{r.file_count} 个</StatusTag>
      ),
    },
    {
      key: 'status',
      title: '状态',
      render: (r) => (
        <StatusTag tone={r.is_enabled ? 'green' : 'orange'}>
          {r.is_enabled ? '启用' : '仅保留历史读取'}
        </StatusTag>
      ),
    },
    {
      key: 'actions',
      title: '操作',
      render: (r) => (
        <div className="flex flex-wrap items-center gap-2.5">
          {!r.is_default && r.is_enabled && (
            <Button
              variant="link-success"
              size="xs"
              icon={<Star className="h-3 w-3" />}
              onClick={() => void handleSetDefault(r)}
            >
              设为默认
            </Button>
          )}
          <Button variant="link" size="xs" icon={<Edit3 className="h-3 w-3" />} onClick={() => openEdit(r)}>
            编辑
          </Button>
          {!r.is_default && (
            <Button
              variant="link-danger"
              size="xs"
              icon={<Trash2 className="h-3 w-3" />}
              onClick={() => void handleDelete(r)}
            >
              删除
            </Button>
          )}
        </div>
      ),
    },
  ];

  const fileColumns: ProColumn<StoredFileOut>[] = [
    {
      key: 'preview',
      title: '文件',
      render: (r) => (
        <div className="flex items-center gap-2">
          {r.content_type.startsWith('image/') && (
            <img src={r.url} alt={r.original_name} className="h-8 w-8 rounded border border-black/10 object-cover" />
          )}
          <span className="max-w-[220px] truncate text-xs font-medium text-black/85">{r.original_name}</span>
        </div>
      ),
    },
    {
      key: 'channel',
      title: '原存储渠道（历史绑定）',
      render: (r) => {
        const meta = PROVIDER_META[r.provider_type] || { label: r.provider_type, tone: 'default' };
        return (
          <div className="flex items-center gap-1.5">
            <StatusTag tone={meta.tone}>{meta.label}</StatusTag>
            <span className="text-[11px] text-black/55">{r.storage_config_name}</span>
          </div>
        );
      },
    },
    { key: 'biz_type', title: '业务类型', render: (r) => <StatusTag tone="default">{r.biz_type}</StatusTag> },
    {
      key: 'size',
      title: '大小',
      render: (r) => <span className="font-mono text-xs">{(r.size_bytes / 1024).toFixed(1)} KB</span>,
    },
    {
      key: 'created_at',
      title: '上传时间',
      render: (r) => <span className="font-mono text-[11px] text-black/55">{r.created_at.slice(0, 19).replace('T', ' ')}</span>,
    },
    {
      key: 'actions',
      title: '操作',
      render: (r) => (
        <a
          href={r.url}
          target="_blank"
          rel="noreferrer"
          className="inline-flex items-center gap-1 text-xs text-[var(--brand-primary)] hover:underline"
        >
          <Eye className="h-3 w-3" /> 预览/下载
        </a>
      ),
    },
  ];

  return (
    <div className="space-y-3.5">
      <div className="flex items-start gap-2.5 rounded-lg border border-emerald-200 bg-emerald-50/70 px-4 py-2.5 text-xs text-emerald-900">
        <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
        <div>
          <span className="font-semibold">历史数据零损保护：</span>
          每个已上传文件永久绑定其原始存储渠道 ID（<code className="font-mono">storage_config_id</code>），并通过统一代理地址 <code className="font-mono">/iam-api/api/v1/files/&#123;id&#125;/content</code> 动态回源。今天使用 MinIO、明天切换为阿里云 OSS 后，<strong>所有历史图片与附件仍可正常预览展示</strong>；仍关联历史文件的渠道禁止物理删除。
        </div>
      </div>

      <div className="ant-card flex items-center justify-between px-4 py-2.5">
        <div className="flex items-center gap-1.5">
          <Button variant={subTab === 'configs' ? 'primary' : 'ghost'} size="md" onClick={() => setSubTab('configs')}>
            存储渠道配置 ({configs.length})
          </Button>
          <Button variant={subTab === 'files' ? 'primary' : 'ghost'} size="md" onClick={() => setSubTab('files')}>
            历史文件台账 ({files.length})
          </Button>
        </div>
        <div className="flex items-center gap-1.5 text-xs text-black/55">
          <CheckCircle2 className="h-3.5 w-3.5 text-emerald-500" />
          当前默认：{configs.find((c) => c.is_default)?.name || '未设置'}
        </div>
      </div>

      {subTab === 'configs' ? (
        <ProTable
          title="动态上传渠道列表（支持本地 / MinIO / S3 / 阿里云 OSS / 腾讯云 COS）"
          columns={cfgColumns}
          data={configs}
          rowKey={(r) => r.id}
          loading={loading}
          onRefresh={() => void loadData()}
          toolbarRight={
            <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={openCreate}>
              新增存储渠道
            </Button>
          }
        />
      ) : (
        <ProTable
          title="全平台已上传文件台账（按原渠道回源展示）"
          columns={fileColumns}
          data={files}
          rowKey={(r) => r.id}
          loading={loading}
          onRefresh={() => void loadData()}
        />
      )}

      <ModalDialog
        open={modalOpen}
        title={editing ? `编辑存储渠道 — ${editing.name}` : '新增存储渠道配置'}
        onClose={() => setModalOpen(false)}
        maxWidthClass="max-w-xl"
      >
        <form onSubmit={handleSave} className="space-y-3 text-xs">
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="tian-required mb-1 block font-medium text-black/75">渠道编码</label>
              <input
                required
                className="ant-input h-9 w-full px-2.5 font-mono text-xs"
                value={code}
                onChange={(e) => setCode(e.target.value)}
                disabled={Boolean(editing)}
                placeholder="如 minio-prod / oss-hz"
              />
            </div>
            <div>
              <label className="tian-required mb-1 block font-medium text-black/75">渠道名称</label>
              <input
                required
                className="ant-input h-9 w-full px-2.5 text-xs"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="如 阿里云 OSS 华东1"
              />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="tian-required mb-1 block font-medium text-black/75">存储类型</label>
              <select
                className="ant-input h-9 w-full px-2.5 text-xs"
                value={providerType}
                onChange={(e) => {
                  const p = e.target.value as StorageConfigOut['provider_type'];
                  setProviderType(p);
                  if (p === 'MINIO' || p === 'RUSTFS') setPathStyle(true);
                  if (p === 'ALIYUN_OSS' || p === 'TENCENT_COS' || p === 'S3') setPathStyle(false);
                }}
              >
                <option value="RUSTFS">RustFS (Apache 2.0 轻量级 S3 兼容)</option>
                <option value="LOCAL">本地磁盘 (LOCAL)</option>
                <option value="MINIO">MinIO (S3 兼容)</option>
                <option value="ALIYUN_OSS">阿里云 OSS (S3 兼容)</option>
                <option value="TENCENT_COS">腾讯云 COS (S3 兼容)</option>
                <option value="S3">AWS S3</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block font-medium text-black/75">路径前缀</label>
              <input
                className="ant-input h-9 w-full px-2.5 font-mono text-xs"
                value={basePrefix}
                onChange={(e) => setBasePrefix(e.target.value)}
                placeholder="uploads"
              />
            </div>
          </div>

          {providerType !== 'LOCAL' && (
            <>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="tian-required mb-1 block font-medium text-black/75">Endpoint</label>
                  <input
                    required
                    className="ant-input h-9 w-full px-2.5 font-mono text-xs"
                    value={endpoint}
                    onChange={(e) => setEndpoint(e.target.value)}
                    placeholder="https://oss-cn-hangzhou.aliyuncs.com"
                  />
                </div>
                <div>
                  <label className="tian-required mb-1 block font-medium text-black/75">Bucket</label>
                  <input
                    required
                    className="ant-input h-9 w-full px-2.5 font-mono text-xs"
                    value={bucket}
                    onChange={(e) => setBucket(e.target.value)}
                    placeholder="my-enterprise-bucket"
                  />
                </div>
              </div>
              <div className="grid grid-cols-3 gap-3">
                <div>
                  <label className="mb-1 block font-medium text-black/75">Region</label>
                  <input
                    className="ant-input h-9 w-full px-2.5 font-mono text-xs"
                    value={region}
                    onChange={(e) => setRegion(e.target.value)}
                    placeholder="us-east-1"
                  />
                </div>
                <div>
                  <label className="mb-1 block font-medium text-black/75">Access Key</label>
                  <input
                    className="ant-input h-9 w-full px-2.5 font-mono text-xs"
                    value={accessKey}
                    onChange={(e) => setAccessKey(e.target.value)}
                  />
                </div>
                <div>
                  <label className="mb-1 block font-medium text-black/75">
                    Secret Key {editing?.has_secret_key ? '（留空保持不变）' : ''}
                  </label>
                  <input
                    type="password"
                    className="ant-input h-9 w-full px-2.5 font-mono text-xs"
                    value={secretKey}
                    onChange={(e) => setSecretKey(e.target.value)}
                    placeholder={editing?.has_secret_key ? '••••••••' : '加密存储'}
                  />
                </div>
              </div>
              <label className="inline-flex items-center gap-2 text-black/70">
                <input type="checkbox" checked={pathStyle} onChange={(e) => setPathStyle(e.target.checked)} />
                使用 Path-Style URL（MinIO 通常勾选，OSS/COS/S3 不勾选）
              </label>
            </>
          )}

          <div>
            <label className="mb-1 block font-medium text-black/75">备注说明</label>
            <input
              className="ant-input h-9 w-full px-2.5 text-xs"
              value={remark}
              onChange={(e) => setRemark(e.target.value)}
              placeholder="渠道用途说明"
            />
          </div>

          <div className="flex items-center gap-4">
            <label className="inline-flex items-center gap-2 text-black/75">
              <input type="checkbox" checked={isEnabled} onChange={(e) => setIsEnabled(e.target.checked)} />
              启用（关闭后不再接受新上传，不影响历史读取）
            </label>
            {!editing && (
              <label className="inline-flex items-center gap-2 text-black/75">
                <input type="checkbox" checked={isDefault} onChange={(e) => setIsDefault(e.target.checked)} />
                创建后设为默认
              </label>
            )}
          </div>

          <div className="flex justify-end gap-2 border-t border-[#f0f0f0] pt-3">
            <Button variant="default" size="md" onClick={() => setModalOpen(false)}>取消</Button>
            <Button type="submit" variant="primary" size="md" loading={saving}>保存</Button>
          </div>
        </form>
      </ModalDialog>
    </div>
  );
};
