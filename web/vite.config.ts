import { defineConfig, type UserConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { snapshotPlugin, previewData } from './tools/catalog.ts'

export default defineConfig(async ({ isPreview, mode }): Promise<UserConfig> => ({
  base: './',
  define: {
    __SOURCE_REF__: JSON.stringify(
      process.env.VERCEL_GIT_COMMIT_SHA || process.env.GITHUB_SHA || 'dev/monorepo',
    ),
  },
  plugins: [vue(), isPreview ? previewData() : await snapshotPlugin(mode)],
  publicDir: false,
  build: { target: 'es2023', sourcemap: false, assetsInlineLimit: 2048, cssCodeSplit: true },
  worker: { format: 'es' },
  server: { host: '127.0.0.1', strictPort: true },
  preview: { host: '127.0.0.1', strictPort: true },
  resolve: { dedupe: ['vue'] },
}))
