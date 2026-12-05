import type { NextConfig } from "next";

// 서버 없이 정적 파일로 내보낸다 (SPEC N1). 이미지는 최적화 서버가 없으므로 끈다.
const nextConfig: NextConfig = {
  output: "export",
  trailingSlash: true,
  images: { unoptimized: true },
};

export default nextConfig;
