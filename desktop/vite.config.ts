import { defineConfig } from 'vite'
import { build as bundle } from 'esbuild'
import vue from '@vitejs/plugin-vue'
import path from 'node:path'

export default defineConfig({
  base: './',
  plugins: [vue(), {
    name: 'kiloray-workflow-runtime',
    apply: 'build',
    async generateBundle() {
      const built = await bundle({
        entryPoints: [path.join(__dirname, 'scripts/workflow-runtime.cjs')],
        bundle: true, platform: 'node', target: 'node22', format: 'cjs', write: false
      })
      this.emitFile({ type: 'asset', fileName: 'workflow-runtime.cjs', source: built.outputFiles[0].text })
    }
  }],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, 'src')
    }
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    rollupOptions: {
      output: {
        // An open window must keep navigating if an update replaces dist/assets.
        // Keep the separate phone window and recording code lazy.
        onlyExplicitManualChunks: true,
        manualChunks(id) {
          if (id.includes('/src/views/') && !id.includes('/PhoneWindowView.vue')) return 'workspace'
        }
      }
    }
  }
})
