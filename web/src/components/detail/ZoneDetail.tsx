"use client";
// 구역 상세 패널 — 지도판 왼쪽 패널 · 모바일 아래 시트 · 노선도판에서 같이 쓴다. (계약: 주 세션 고정, 본문은 detail 담당 에이전트)
import type { Item, Zone } from "@/lib/types";

export interface ZoneDetailProps {
  zone: Zone;
  items: Item[]; // 이 구역의 소식 · 영상만 걸러서 넘긴다
  officialAsOf: string;
  tradesAsOf: string;
  onClose: () => void;
  /** 처음 열 탭 */
  initialTab?: "trades" | "progress";
}

export default function ZoneDetail({ zone, onClose }: ZoneDetailProps) {
  return (
    <section aria-label={`${zone.name} 상세`}>
      <h1>{zone.name}</h1>
      <button type="button" onClick={onClose} aria-label="닫기">
        ✕
      </button>
    </section>
  );
}
