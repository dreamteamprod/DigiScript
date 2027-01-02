import { defineConfig } from 'vitest/config';
import vue from '@vitejs/plugin-vue';
import path from 'node:path';

export default defineConfig({
  plugins: [vue()],
  test: {
    globals: true,
    environment: 'jsdom',
    exclude: ['**/node_modules/**', '**/dist/**', 'e2e/**'],
    passWithNoTests: true,
    reporters: ['default', 'junit'],
    outputFile: {
      junit: './junit/test-results.xml',
    },
    coverage: {
      provider: 'v8',
      // Report every source file, including ones no test imports.
      include: ['src/**/*.{ts,vue}'],
      exclude: ['src/**/*.{test,spec}.ts', 'src/**/*.d.ts', 'src/**/__tests__/**'],
      // SonarCloud resolves lcov paths from the repository root, not client/.
      reporter: ['text-summary', ['lcov', { projectRoot: '..' }]],
    },
    isolate: true,
    pool: 'threads',
    css: false,
    clearMocks: true,
  },
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
});
