/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  output: "standalone",
  // Use fixed port for development
  env: {
    PORT: '3000',
  },
  // On Windows, set the port via env
  // Serialize the static-generation / page-data workers.
  //
  // On this Windows filesystem, Next 14.2.18 intermittently races while
  // collecting page data and fails with a spurious, non-deterministic error:
  //
  //   PageNotFoundError: Cannot find module for page: /<some-page>
  //   code: 'ENOENT'
  //
  // The failing page changes between runs even though every page exists and
  // compiles, and re-running the same build succeeds -- so it is a worker race,
  // not a code problem. Forcing a single worker removes the race at the cost of
  // a slower build.
  experimental: {
    cpus: 1,
  },
  async redirects() {
    return [
      {
        source: "/",
        destination: "/dashboard",
        permanent: false,
      },
    ];
  },
};
module.exports = nextConfig;
