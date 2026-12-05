import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

import "@testing-library/jest-dom/vitest";

// vitest.config.ts에서 globals를 켜지 않았으므로 Testing Library의 자동 cleanup이
// 걸리지 않는다. 직접 등록하지 않으면 이전 테스트의 DOM이 남아 조회가 어긋난다.
afterEach(cleanup);
