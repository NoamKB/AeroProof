import type { NextConfig } from "next";

// The browser only talks to this server. Route handlers forward /api/* to compliance-api
// (API_URL, read at runtime) with the reviewer's token from an httpOnly cookie (decisions R5).
const nextConfig: NextConfig = {
  output: "standalone", // a small self-contained server for the Docker image
  poweredByHeader: false,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
