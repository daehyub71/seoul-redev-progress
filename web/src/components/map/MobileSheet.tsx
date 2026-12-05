"use client";
// 구역 패널 — 데스크톱은 왼쪽 380px 칸, 휴대폰은 아래 시트(120px · 380px · 전체 높이).
import type { ReactNode } from "react";

/** 시트 높이 단계 */
export type SheetLevel = "min" | "mid" | "full";

interface MobileSheetProps {
  level: SheetLevel;
  onLevel: (l: SheetLevel) => void;
  children: ReactNode;
}

/** 휴대폰 높이 — 데스크톱에서는 무시된다 */
const HEIGHT: Record<SheetLevel, string> = {
  min: "max-[899px]:h-[120px]",
  mid: "max-[899px]:h-[380px]",
  full: "max-[899px]:h-dvh",
};

/** 패널 칸 — 데스크톱은 고정 칸, 휴대폰은 아래에서 올라오는 시트 */
export default function MobileSheet({ level, onLevel, children }: MobileSheetProps) {
  const next: SheetLevel = level === "full" ? "mid" : "full";
  return (
    <aside
      aria-label="구역 목록과 상세"
      className={`flex min-h-0 flex-col bg-white min-[900px]:relative min-[900px]:h-full min-[900px]:w-[380px] min-[900px]:shrink-0 min-[900px]:border-r min-[900px]:border-[#E1E4E9] max-[899px]:absolute max-[899px]:inset-x-0 max-[899px]:bottom-0 max-[899px]:z-[1100] max-[899px]:rounded-t-2xl max-[899px]:shadow-[0_-4px_16px_rgba(0,0,0,.15)] ${HEIGHT[level]}`}
    >
      <div className="flex shrink-0 items-center justify-center py-2 min-[900px]:hidden">
        <button
          type="button"
          aria-label={level === "min" ? "구역 목록 펼치기" : "구역 목록 접기"}
          onClick={() => onLevel(level === "min" ? "mid" : "min")}
          className="h-1 w-10 rounded-full bg-[#C3C8D1]"
        />
        <button
          type="button"
          onClick={() => onLevel(next)}
          className="absolute right-3 top-2 h-8 px-2 text-[12px] font-bold text-[#1F5BD6] min-[900px]:hidden"
        >
          {level === "full" ? "접기" : "전체 보기"}
        </button>
      </div>
      <div className="flex min-h-0 flex-1 flex-col">{children}</div>
    </aside>
  );
}
