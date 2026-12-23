import createNextIntlPlugin from "next-intl/plugin";

const withNextIntl = createNextIntlPlugin();

/** @type {import('next').NextConfig} */
const nextConfig = {
  poweredByHeader: false,
  // The /cited reference workbooks take up to about a minute to build cold;
  // the default 30 s proxy timeout turned those downloads into 500s.
  // isrFlushToDisk stays off: each fetched document URL otherwise becomes a
  // file under .next/cache that is never deleted.
  experimental: { proxyTimeout: 180_000, isrFlushToDisk: false },
  async rewrites() {
    // Proxy API calls to the backend in development; in docker, set API_PROXY_URL.
    const api = process.env.API_PROXY_URL || "http://localhost:8000";
    return [
      { source: "/api/:path*", destination: `${api}/api/:path*` },
      // The CC BY-SA 4.0 dump files the backend serves from the landing dir; the
      // backend adds the noindex header and the content types.
      { source: "/dumps/:path*", destination: `${api}/api/v1/dumps/:path*` },
    ];
  },
  async headers() {
    // CSP is left out: Next's inline bootstrap scripts need nonces first.
    return [
      {
        // The public discrepancies report and the dump files are public
        // but unlinked on purpose: no crawler may list them, and no other
        // page or sitemap links to them.
        source: "/:inst/discrepancies",
        headers: [{ key: "X-Robots-Tag", value: "noindex, nofollow" }],
      },
      {
        source: "/dumps/:path*",
        headers: [{ key: "X-Robots-Tag", value: "noindex, nofollow" }],
      },
      {
        source: "/:path*",
        headers: [
          { key: "Strict-Transport-Security", value: "max-age=31536000" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
        ],
      },
    ];
  },
};

export default withNextIntl(nextConfig);
