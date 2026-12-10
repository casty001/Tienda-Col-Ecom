import type { NextConfig } from "next"

const nextConfig: NextConfig = {
  images: {
    remotePatterns: [
      {
        protocol: "https",
        hostname: "res.cloudinary.com",
      },
    ],
  },
  experimental: {
    // 👇 Aumenta el límite del proxy a 100 MB para permitir videos
    proxyClientMaxBodySize: '100mb',
  },
}

export default nextConfig