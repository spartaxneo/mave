import react from "@vitejs/plugin-react";
import { defineConfig } from "electron-vite";
import path from "node:path";

export default defineConfig({
  main: {},
  preload: {},
  renderer: {
    plugins: [react()],
    resolve: {
      alias: {
        "@mave/ui": path.resolve(__dirname, "../../packages/ui/src"),
        "@os1/ui": path.resolve(__dirname, "../../packages/ui/src"),
      },
    },
  },
});
