import type { Config } from 'jest';
const config: Config = {
  coverageReporters: ['lcov'] as const,
  coverageThreshold: {
    global: {
      lines: 88,
      functions: 72,
    },
    [`src/${process.env.MOD}/`]: {
      lines: 90,
    },
  },
} satisfies Config;
export default config;
