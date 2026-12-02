import withPWA from "next-pwa"

const nextConfig = {
  reactStrictMode: true,
  images: {
    remotePatterns: [
      {
        protocol: "https",
        hostname: "api.daragent.ru",
      },
      {
        protocol: "https",
        hostname: "cdn.daragent.ru",
      },
    ],
  },
  async rewrites() {
    // Inside a container `localhost` is the web container itself. Deployments
    // set API_PROXY_TARGET to the backend service name/URL.
    const target = process.env.API_PROXY_TARGET || "http://localhost:8000";
    return [
      {
        source: "/api/:path*",
        destination: `${target}/api/:path*`,
      },
    ];
  },
}

export default withPWA({
  dest: "public",
  register: true,
  skipWaiting: true,
  disable: process.env.NODE_ENV === "development",
})(nextConfig)
