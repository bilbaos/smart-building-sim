/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        // Paleta stref taryfy G13s - uzywana zarowno na wykresach, jak i w legendzie.
        zone: {
          night: '#1d4ed8',
          offpeak: '#0d9488',
          peak: '#dc2626',
        },
        surface: {
          DEFAULT: '#0f172a',
          raised: '#1e293b',
          border: '#334155',
        },
      },
      fontFamily: {
        sans: ['Inter', 'system-ui', 'Segoe UI', 'sans-serif'],
        mono: ['JetBrains Mono', 'Consolas', 'monospace'],
      },
    },
  },
  plugins: [],
};
