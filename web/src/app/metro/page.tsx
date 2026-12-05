import { Suspense } from "react";

import MetroScreen from "@/components/metro/MetroScreen";

/** 노선도 화면 (F31). 쿼리 값을 읽으므로 Suspense 로 감싼다. */
export default function Page() {
  return (
    <Suspense fallback={null}>
      <MetroScreen />
    </Suspense>
  );
}
