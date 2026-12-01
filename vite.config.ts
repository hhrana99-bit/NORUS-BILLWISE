import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import fs from 'fs';
import path from 'path';
import {fileURLToPath} from 'url';
import {defineConfig, loadEnv} from 'vite';
import {resolveDemoMode} from './src/config/demoMode.ts';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

export const DEMO_MODE_PRODUCTION_ERROR =
  '[NORUS BILLWISE SECURITY ERROR] VITE_DEMO_MODE="true" is strictly prohibited in production builds because it bypasses authentication with synthetic sample data. Unset VITE_DEMO_MODE or set VITE_DEMO_MODE="false" before running a production build.';

export function assertProductionDemoModeDisabled(
  mode: string,
  envDir: string = process.cwd(),
  processEnv: NodeJS.ProcessEnv = process.env
): void {
  const fileEnv = loadEnv(mode, envDir, 'VITE_');
  const effectiveDemoMode =
    processEnv.VITE_DEMO_MODE ?? fileEnv.VITE_DEMO_MODE;
  if (mode === 'production' && resolveDemoMode({VITE_DEMO_MODE: effectiveDemoMode})) {
    throw new Error(DEMO_MODE_PRODUCTION_ERROR);
  }
}

export default defineConfig(({mode}) => {
  assertProductionDemoModeDisabled(mode, process.cwd());

  return {
    plugins: [
      react(),
      tailwindcss(),
      // Copies src/assets into dist/ so root-relative URLs like
      // "/src/assets/images/..." (e.g. generate_image output) still resolve
      // in production builds. Do not remove.
      {
        name: 'copy-unbundled-src-assets',
        apply: 'build',
        closeBundle(error?: Error): void {
          if (error) {
            return;
          }
          const distDir = path.resolve(__dirname, 'dist');
          const srcAssets = path.resolve(__dirname, 'src/assets');
          const distAssets = path.resolve(distDir, 'src/assets');
          if (fs.existsSync(distDir) && fs.existsSync(srcAssets)) {
            fs.cpSync(srcAssets, distAssets, {recursive: true, force: true});
          }
        },
      },
    ],
    resolve: {
      alias: {
        '@': path.resolve(__dirname, '.'),
      },
    },
    server: {
      // HMR is disabled in AI Studio via DISABLE_HMR env var.
      // Do not modify—file watching is disabled to prevent flickering during agent edits.
      hmr: process.env.DISABLE_HMR !== 'true',
      // Disable file watching when DISABLE_HMR is true to save CPU during agent edits.
      watch: process.env.DISABLE_HMR === 'true' ? null : {},
      proxy: {
        '/api': {
          target: process.env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:8000',
          changeOrigin: true,
        },
      },
    },
  };
});
