import { fileURLToPath } from 'node:url'
import { defineConfig, mergeConfig } from 'vite'

import config from '../vite.config.ts'

// This config is used only by Playwright. The production app loads the Clerk SDK.
export default mergeConfig(config, defineConfig({
  define: { 'import.meta.env.VITE_CLERK_PUBLISHABLE_KEY': JSON.stringify('playwright-fixture') },
  resolve: {
    alias: { '@clerk/react': fileURLToPath(new URL('./fixtures/clerk.tsx', import.meta.url)) },
  },
}))
