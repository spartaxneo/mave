import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import path from 'path';

export default defineConfig({
  root: path.resolve(__dirname, 'src/renderer'),
  plugins: [react()],
  server: {
    port: 9000,
    host: '0.0.0.0',
    proxy: {
      '/mave': {
        target: 'http://127.0.0.1:8787',
        ws: true,
        changeOrigin: true,
      },
      '/os1': {
        target: 'http://127.0.0.1:8787',
        ws: true,
        changeOrigin: true,
      },
      '/health': {
        target: 'http://127.0.0.1:8787',
        changeOrigin: true,
      },
    },
  },
  resolve: {
    alias: {
      '@mave/ui': path.resolve(__dirname, '../../packages/ui/src'),
      '@os1/ui': path.resolve(__dirname, '../../packages/ui/src'),
    },
  },
});
