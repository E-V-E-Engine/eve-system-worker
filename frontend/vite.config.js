import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import path from "path"
import { viteStaticCopy } from 'vite-plugin-static-copy'

export default defineConfig({
  plugins: [
    react(),
    tailwindcss(),
    viteStaticCopy({
      targets: [
        { src: 'public/bg.jpg', dest: '' },
        { src: 'public/blur-gradient.jpg', dest: '' },
        { src: 'public/bg-logo.png', dest: '' },
      ]
    })
  ],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  server: {
    host: true,
  },
  build: {
    chunkSizeWarningLimit: 1000,
  },
})
//npm install vite-plugin-static-copy --save-dev