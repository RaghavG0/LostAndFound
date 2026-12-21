import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Dev-only: lets `next dev` accept requests from these hosts. Has no effect in production.
  allowedDevOrigins: ["localhost", "127.0.0.1"],
  turbopack: {
    root: __dirname,
  },
  // Item images are plain <img> tags pointing at Cloudinary's CDN (which already resizes,
  // compresses and negotiates WebP/AVIF), so next/image remotePatterns are not needed.
};

export default nextConfig;
