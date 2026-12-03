import { defineConfig } from 'vite';
import { tanstackStart } from '@tanstack/react-start/plugin/vite';
import react from '@vitejs/plugin-react';
import tailwind from '@tailwindcss/vite';
import tsconfigPaths from 'vite-tsconfig-paths';
// Changes with every build, so the browser never restores a query cache saved by another build (response shapes may differ).
const BUILD_ID = (globalThis as any).process?.env?.BUILD_ID ?? String(Date.now());
export default defineConfig({ define: { __BUILD_ID__: JSON.stringify(BUILD_ID) }, plugins: [tsconfigPaths(), tailwind(), tanstackStart(), react()], server: { proxy: { '/api/mop': { target: 'http://127.0.0.1:8092', changeOrigin: false } } } });
