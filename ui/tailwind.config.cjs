const v = (name) => `rgb(var(--${name}) / <alpha-value>)`;

module.exports = {
  content: ['./index.html', './src/**/*.{js,jsx,ts,tsx}'],
  theme: {
    extend: {
      colors: {
        page: v('page'), card: v('card'), sunk: v('sunk'), line: v('line'),
        ink: v('ink'), soft: v('soft'), faint: v('faint'),
        brand: v('brand'), 'on-brand': v('on-brand'), 'brand-ink': v('brand-ink'),
        good: v('good'), warn: v('warn'), bad: v('bad'),
        k1: v('k1'), k2: v('k2'), k3: v('k3'),
      },
      fontFamily: {
        sans: ['ui-sans-serif', 'system-ui', '-apple-system', 'Segoe UI', 'Roboto', 'sans-serif'],
        mono: ['ui-monospace', 'SF Mono', 'Menlo', 'Consolas', 'monospace'],
      },
    },
  },
  plugins: [],
};
