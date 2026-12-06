import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // The /api/* proxy to the backend lives in app/api/[...path]/route.ts (reads BACKEND_URL at runtime).
  poweredByHeader: false,
  // Production image ships only the traced server files (no full node_modules): much smaller.
  output: "standalone",
  turbopack: {
    // Pin the workspace root: a stray package-lock.json higher up (e.g. in $HOME) would otherwise be picked.
    root: __dirname,
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
