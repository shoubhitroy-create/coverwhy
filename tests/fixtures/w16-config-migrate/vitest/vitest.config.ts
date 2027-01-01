import { defineConfig } from 'vitest/config';

export default defineConfig({
  test: {
    coverage: {
      provider: 'v8',
      reporter: ['text', 'lcov'],
      reportsDirectory: 'cov-out',
      thresholds: {
        lines: 85,
        branches: 75,
        functions: 80,
        statements: 86,
        autoUpdate: true,
        perFile: true,
        'src/core/**': {
          lines: 95,
          branches: 90,
        },
      },
    },
  },
});
