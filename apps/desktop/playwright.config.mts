import { defineConfig } from '@playwright/test'

export default defineConfig({ testDir: 'e2e', testMatch: '*.spec.mts', timeout: 120_000, workers: 2, fullyParallel: true, reporter: 'line', outputDir: 'dist/e2e' })
