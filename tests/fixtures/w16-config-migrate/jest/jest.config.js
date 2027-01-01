// Dynamic + static mix (must NEVER eval!)
const base = require('./jest.base.js');
module.exports = {
  ...base,
  coverageDirectory: process.env.COV_DIR || 'coverage',
  coverageReporters: ['lcov', 'json'],
  coverageThreshold: {
    global: {
      lines: 78,
      branches: process.env.BRANCH_MIN,
      statements: 80,
    },
  },
};
