/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        ink: '#17212b',
        paper: '#f4f6f4',
        brand: {
          50: '#effaf5',
          100: '#d8f3e7',
          200: '#b0e6d0',
          300: '#7dd3b3',
          400: '#48b991',
          500: '#269c77',
          600: '#187d60',
          700: '#14634e',
          800: '#124f40',
          900: '#0f4136',
        },
      },
      boxShadow: {
        card: '0 1px 2px rgba(15, 23, 42, 0.04), 0 8px 24px -16px rgba(15, 23, 42, 0.25)',
      },
      fontFamily: {
        sans: ['-apple-system', 'BlinkMacSystemFont', '"Segoe UI"', 'Roboto', '"Helvetica Neue"', 'Arial', 'sans-serif'],
      },
    },
  },
  plugins: [],
}
