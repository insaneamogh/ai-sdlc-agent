const colors = require('tailwindcss/colors');

module.exports = {
  content: ['./index.html', './src/**/*.{js,jsx,ts,tsx}'],
  theme: {
    extend: {
      // Names for what a colour does, used by the coding sessions. k1-k3 mark the kinds of steps in a trace
      // and were checked for colour-blind separation on this background.
      colors: {
        page: colors.zinc[950], card: '#131316', sunk: '#1f1f23', line: colors.zinc[800],
        ink: colors.zinc[100], soft: colors.zinc[400], faint: '#8b8b95',
        brand: colors.orange[700], 'on-brand': '#ffffff', 'brand-ink': colors.orange[400],
        good: colors.emerald[400], warn: colors.amber[400], bad: colors.red[400],
        k1: '#338ced', k2: '#e76624', k3: '#00a888',
      },
    },
  },
  plugins: [],
}
