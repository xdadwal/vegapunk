import { readFileSync } from 'node:fs'

import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// The version shown in the sidebar: the frontend's own, which a release sets to the backend's.
const { version } = JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf8')) as { version: string }

export default defineConfig({
  plugins: [react()],
  define: {
    __APP_VERSION__: JSON.stringify(version),
  },
  server: {
    proxy: {
      '/api': 'http://localhost:8000',
      // The MCP endpoint for coding agents (Settings > Access shows this origin's /mcp).
      '/mcp': 'http://localhost:8000',
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: './src/test-setup.ts',
    // Coverage instrumentation slows tests and CI runners are slower than a laptop; this only
    // matters for a slow or hung test, so a timing flake does not block the required check.
    testTimeout: 15_000,
    coverage: {
      provider: 'v8',
      reporter: ['text-summary', 'json-summary', 'lcov'],
      include: ['src/**/*.{ts,tsx}'],
      exclude: [
        'src/**/*.test.{ts,tsx}',
        'src/test-fixtures.ts',
        'src/test-probe.tsx',
        'src/test-setup.ts',
        'src/test-utils.tsx',
        'src/main.tsx',
        'src/types.ts',
        'src/**/*.d.ts',
        'src/**/*.css',
      ],
      // A regression guard, not a target: about 3 points under what was measured on
      // 2026-11-27 (lines 97.8, statements 96.4, functions 96.0, branches 91.3).
      thresholds: {
        lines: 94,
        statements: 93,
        functions: 93,
        branches: 88,
      },
    },
  },
})
