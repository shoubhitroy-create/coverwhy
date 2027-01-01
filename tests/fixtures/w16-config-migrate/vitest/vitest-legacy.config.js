export default {
  test: {
    coverage: {
      provider: 'istanbul',
      reporter: ['cobertura'],
      lines: 70,
      branches: 60,
      100: false,
    },
  },
};
