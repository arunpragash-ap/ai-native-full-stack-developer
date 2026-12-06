import type { NextConfig } from "next";

// Locally (and in Docker Compose) Next.js proxies /api/* to FastAPI so the browser stays same-origin.
// On AWS, CloudFront/ALB route /api/* straight to FastAPI and this rewrite is never reached.
// Rewrites are resolved at BUILD time: set API_INTERNAL_URL when running `next build`
// (the Dockerfile takes it as a build arg). Changing it at runtime has no effect.
const apiUrl = process.env.API_INTERNAL_URL || "http://localhost:8000";

const nextConfig: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${apiUrl}/api/:path*` }];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          // Personalized pages must never be cached by CloudFront or browsers.
          { key: "Cache-Control", value: "private, no-store" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "same-origin" },
        ],
      },
    ];
  },
};

export default nextConfig;
