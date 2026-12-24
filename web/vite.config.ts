import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, '.', '');
  const iamTarget = env.VITE_IAM_API_TARGET || 'http://127.0.0.1:8001';
  const isProd = mode === 'production';

  return {
    plugins: [react(), tailwindcss()],
    esbuild: isProd
      ? {
          drop: ['console', 'debugger'],
        }
      : undefined,
    build: {
      target: 'es2022',
      cssCodeSplit: true,
      sourcemap: false,
      reportCompressedSize: true,
      rollupOptions: {
        output: {
          manualChunks(id) {
            if (!id.includes('node_modules')) return undefined;
            if (
              id.includes('/node_modules/react/') ||
              id.includes('/node_modules/react-dom/') ||
              id.includes('/node_modules/scheduler/')
            ) {
              return 'vendor-react';
            }
            if (id.includes('/node_modules/lucide-react/')) {
              return 'vendor-icons';
            }
            return 'vendor-misc';
          },
          chunkFileNames: 'assets/[name]-[hash].js',
          entryFileNames: 'assets/[name]-[hash].js',
          assetFileNames: 'assets/[name]-[hash][extname]',
        },
      },
    },
    server: {
      port: 5173,
      strictPort: false,
      proxy: {
        '/iam-api': {
          target: iamTarget,
          changeOrigin: true,
          rewrite: (path) => path.replace(/^\/iam-api/, ''),
        },
        '/iot-api': {
          target: env.VITE_IOT_API_TARGET || 'http://127.0.0.1:8002',
          changeOrigin: true,
          rewrite: (path) => path.replace(/^\/iot-api/, ''),
        },
        '/scheduler-api': {
          target: env.VITE_SCHEDULER_API_TARGET || 'http://127.0.0.1:8005',
          changeOrigin: true,
          rewrite: (path) => path.replace(/^\/scheduler-api/, ''),
        },
        '/ai-api': {
          target: env.VITE_AI_API_TARGET || 'http://127.0.0.1:8006',
          changeOrigin: true,
          rewrite: (path) => path.replace(/^\/ai-api/, ''),
        },
      },
    },
  };
});
