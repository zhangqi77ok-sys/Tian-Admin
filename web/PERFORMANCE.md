# Frontend Performance, Bundle Optimization & Production Serving Guide

This document records the production build architecture, bundle splitting measurements, runtime optimizations, and Nginx/Docker serving configuration for the **智慧 EHS 管理平台** (JeecgBoot / RuoYi-Vue enterprise admin console under `web/`).

## 1. Bundle & Code-Splitting Breakdown

Production build command:

```bash
npm run build
# Runs: tsc -b && vite build && node scripts/compress-dist.mjs
```

### Before vs. After Code-Splitting

| Metric | Before (Monolithic Bundle) | After (RuoYi/JeecgBoot Shell + Route Splitting) |
| --- | ---: | ---: |
| App shell entry chunk (`index-*.js`) | 378.97 kB (105.88 kB gzip) | **47.50 kB** (14.96 kB gzip / 12.80 kB brotli) |
| Shared `vendor-react` (1-yr immutable cache) | Bundled into app entry | **217.73 kB** (67.34 kB gzip / 58.06 kB brotli) |
| Shared `vendor-icons` (`lucide-react`) | Bundled into app entry | **25.66 kB** (5.57 kB gzip / 4.74 kB brotli) |
| Initial Dashboard JS (`index` + `vendor-*` + `DashboardPage` + `ProTable`) | 105.88 kB gzip | **95.33 kB gzip / 81.97 kB brotli** |
| Non-active pages (`Login`, `Tenants`, `Governance`, `Hazards`, `Traces`) | All parsed upfront | **0 kB** (loaded on demand via `React.lazy`) |

### Measured Asset Sizes (`dist/`)

> Measurements from `npm run build` (`vite build` + `scripts/compress-dist.mjs` using Node `zlib` gzip level 9 and Brotli quality 11):

| Asset | Role | Raw (KiB) | Gzip (KiB) | Brotli (KiB) | Brotli Savings |
| --- | --- | ---: | ---: | ---: | ---: |
| `index.html` | SPA shell (`no-cache`) | 0.70 | 0.46 | 0.29 | 58.5% |
| `assets/index-*.css` | AntD/JeecgBoot + Tailwind v4 theme CSS | 65.72 | 11.63 | 9.36 | 85.8% |
| `assets/index-*.js` | Admin Shell (Sidebar, Navbar, TagsView, SettingsDrawer, `apiClient`) | 47.50 | 14.96 | 12.80 | 73.0% |
| `assets/vendor-react-*.js` | `react`, `react-dom`, `scheduler` | 217.73 | 67.34 | 58.06 | 73.3% |
| `assets/vendor-icons-*.js` | Tree-shaken `lucide-react` icons | 25.66 | 5.57 | 4.74 | 81.5% |
| `assets/ProTable-*.js` | Shared JeecgBoot/RuoYi ProTable + Pagination + CSV export | 6.38 | 2.51 | 2.13 | 66.7% |
| `assets/ModalDialog-*.js` | Shared native `<dialog>` accessible modal | 1.74 | 0.87 | 0.74 | 57.1% |
| `assets/SearchCard-*.js` | Shared horizontal SearchCard bar | 1.20 | 0.59 | 0.50 | 58.1% |
| `assets/SplitLayout-*.js` | Shared Left-Tree + Right-CRUD SplitLayout | 0.34 | 0.25 | 0.22 | 34.8% |
| `assets/LoginPage-*.js` | Lazy route: Enterprise Split Login Page | 6.65 | 2.77 | 2.27 | 65.9% |
| `assets/DashboardPage-*.js` | Lazy route: 工作台首页 | 15.97 | 4.95 | 4.24 | 73.5% |
| `assets/TenantsOrgPage-*.js` | Lazy route: 租户管理 & 部门与安全网格 | 18.41 | 5.59 | 4.73 | 74.3% |
| `assets/GovernanceSimulatorPage-*.js` | Lazy route: 用户/角色/SoD 代理 & What-If 模拟器 | 22.79 | 6.70 | 5.69 | 75.0% |
| `assets/HazardsAiPage-*.js` | Lazy route: 隐患排查台账 & AI Agent HITL | 24.08 | 7.57 | 6.41 | 73.4% |
| `assets/TraceExplorerPage-*.js` | Lazy route: 全链路追踪 & 审计日志 | 22.94 | 6.67 | 5.80 | 74.7% |
| **TOTAL (15 files)** | **All static assets combined** | **477.82** | **138.44** | **117.98** | **75.3%** |

### Vite Production Configuration (`vite.config.ts`)

- `build.target: 'es2022'` — avoids unnecessary legacy transpilation overhead for modern browsers.
- `build.cssCodeSplit: true` — enables per-chunk CSS splitting.
- `esbuild.drop: ['console', 'debugger']` (production mode only) — strips debug logs from production bundles.
- `build.rollupOptions.output.manualChunks` — isolates `vendor-react` and `vendor-icons` from frequently changing application code to maximize browser cache hit rate across deploys.
- `scripts/compress-dist.mjs` — zero-dependency Node `zlib` post-build step generating `.gz` and `.br` siblings alongside every compressible asset in `dist/` for zero-CPU Nginx serving.

## 2. Runtime & Network Performance Optimizations

1. **Route-Level Code Splitting (`src/App.tsx`)**:
   - All 6 page bundles (`LoginPage`, `DashboardPage`, `TenantsOrgPage`, `GovernanceSimulatorPage`, `HazardsAiPage`, `TraceExplorerPage`) are loaded lazily with `React.lazy()` wrapped in `<Suspense fallback={<PageSkeleton />}>`.
2. **Request Cancellation & GET Deduplication (`src/lib/apiClient.ts`)**:
   - Full `AbortSignal` support cancels stale in-flight requests when switching tabs, tenants, or trace filters; intentional `AbortError` cancellations never trigger false `GlobalErrorBanner` alerts.
   - Concurrent identical `GET` requests (same URL + active tenant/user context) share a single in-flight network promise to prevent redundant backend/shard queries during rapid UI state transitions.
3. **Debounced Trace Search & Memoized Lists (`src/pages/TraceExplorerPage.tsx`, `src/pages/TenantsOrgPage.tsx`)**:
   - Text filter inputs (`trace_id`, `min_duration_ms`, `db_shard_key`) are debounced by **250 ms** and backed by `AbortController`.
   - Waterfall timeline rows (`WaterfallRow`) and hierarchical tenant nodes (`TenantTreeBranch`) are wrapped in `React.memo` with `useMemo`-stabilized tree/bounds calculations.
4. **CSS Rendering Containment (`src/index.css`) & Zero Blocking Fonts (`index.html`)**:
   - Long table rows (`.ehs-table tbody tr`) and waterfall/list rows (`.cv-row`) use `content-visibility: auto; contain-intrinsic-size: auto 44px;` so off-screen rows skip layout and paint until scrolled into view.
   - `index.html` uses local Chinese enterprise UI + monospace font stacks with **zero render-blocking external font requests**, keeping First Contentful Paint (FCP) immediate even in air-gapped intranet deployments.

## 3. Docker & Nginx Production Caching & Proxy Strategy

- **Multi-stage image (`web/Dockerfile`)**:
  - Builder (`node:22-alpine`): `npm ci && npm run build` (emits `dist/` + `.gz`/`.br`).
  - Runtime (`nginx:1.27-alpine`): serves only compiled static assets + `nginx.conf`, with built-in container `HEALTHCHECK` against `http://127.0.0.1/healthz`.
- **Caching & Compression (`web/nginx.conf`)**:
  - `gzip on; gzip_static on;` serves pre-compressed `.gz` assets with zero per-request CPU cost (and `.br` files are ready for CDNs/Brotli-enabled ingress).
  - `/assets/*`: `Cache-Control: public, max-age=31536000, immutable`.
  - `/index.html` and SPA fallback routes: `Cache-Control: no-cache, no-store, must-revalidate`.
  - Security headers enforced on all static responses: `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: strict-origin-when-cross-origin`.
- **Zero-Trust & Distributed Tracing Reverse Proxy (`web/nginx.conf`)**:
  - `/iam-api/` → `http://iam-service:8001/` (prefix stripped)
  - `/hazard-api/` → `http://hazard-service:8002/` (prefix stripped)
  - Preserves `Host`, `X-Real-IP`, `Authorization`, `X-Actor-Id`, `X-Internal-Context`, `traceparent`, `X-Trace-Id`, `X-Span-Id`, and `Idempotency-Key`.
