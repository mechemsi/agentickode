import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    host: true,
    allowedHosts: ["autodev.localhost", "autodev-api.localhost"],
    proxy: {
      // As an object: the short form changes the Host header, which the login check compares.
      "/api": {
        target: "http://backend:8000",
        // Tell the login limit who is asking. Not `xfwd`: that also changes X-Forwarded-Proto.
        configure: (proxy) => {
          proxy.on("proxyReq", (proxyRequest, request) => {
            const hops = [request.headers["x-forwarded-for"], request.socket.remoteAddress];
            proxyRequest.setHeader("X-Forwarded-For", hops.filter(Boolean).join(", "));
          });
        },
      },
      "/ws": { target: "ws://backend:8000", ws: true },
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/__tests__/setup.ts"],
  },
});
