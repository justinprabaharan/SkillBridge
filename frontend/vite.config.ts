import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [
    react(),
    {
      name: "local-only-demo",
      configResolved(config) {
        if (config.server.host !== "127.0.0.1" || config.preview.host !== "127.0.0.1") {
          throw new Error(
            "The assignment demo requires frontend dev and preview servers to bind to 127.0.0.1; development identity is not authentication.",
          );
        }
      },
    },
  ],
  server: { host: "127.0.0.1" },
  preview: { host: "127.0.0.1" },
});
