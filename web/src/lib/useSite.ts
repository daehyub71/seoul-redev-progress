"use client";
// 화면 공용 자료 받기 — public/data/site.json 을 한 번만 받아 나눠 쓴다. (주 세션 고정)
import { useEffect, useState } from "react";

import type { SiteData, TradeFile } from "./types";

let cache: Promise<SiteData> | null = null;

/** site.json 을 받는다(모듈 안에서 한 번만). */
export function loadSite(): Promise<SiteData> {
  if (!cache) {
    cache = fetch("/data/site.json").then((r) => {
      if (!r.ok) throw new Error(`site.json HTTP ${r.status}`);
      return r.json() as Promise<SiteData>;
    });
  }
  return cache;
}

/** 화면에서 쓰는 훅. 받는 중이면 data=null. */
export function useSite(): { data: SiteData | null; error: string | null } {
  const [data, setData] = useState<SiteData | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    loadSite().then(
      (d) => alive && setData(d),
      (e: unknown) => alive && setError(String(e)),
    );
    return () => {
      alive = false;
    };
  }, []);
  return { data, error };
}

/** 구역별 실거래 파일 (없으면 null — data 브랜치를 못 받은 빌드). */
export async function loadTrades(zoneId: string): Promise<TradeFile | null> {
  const r = await fetch(`/data/trades/${encodeURIComponent(zoneId)}.json`);
  if (!r.ok) return null;
  return (await r.json()) as TradeFile;
}
