"use client";
// 소식 화면 (F17): 고시 소식 · 최근 진행 구역 · 평당가 구간별 구역 · 새로 생긴 구역
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMemo, useState, type FormEvent, type ReactNode } from "react";

import { StageBadge } from "@/components/metro/parts";
import TopBar from "@/components/TopBar";
import { formatMan, KIND_LABEL, VERDICT_STYLE } from "@/lib/format";
import { kindCounts, newZoneDate, newZoneRows, priceBuckets, recentNotices, recentUpdates, searchHref } from "@/lib/news";
import { useSite } from "@/lib/useSite";

/** 소식 · 최근 진행 · 새 구역에 싣는 최대 개수 */
const NOTICE_LIMIT = 10;
const UPDATE_LIMIT = 8;

/**
 * 소식 화면 본체.
 */
export default function NewsScreen() {
  const { data: site, error } = useSite();
  const router = useRouter();
  const [q, setQ] = useState("");

  const lists = useMemo(() => {
    if (!site) return null;
    return {
      notices: recentNotices(site.items, NOTICE_LIMIT),
      updates: recentUpdates(site.zones, UPDATE_LIMIT),
      buckets: priceBuckets(site.zones),
      newZones: newZoneRows(site.zones),
      kinds: kindCounts(site.zones),
    };
  }, [site]);

  const onSubmit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    router.push(searchHref(q));
  };

  if (error) {
    return (
      <>
        <TopBar active="news" />
        <main className="p-6 text-[14px]">자료를 불러오지 못했다: {error}</main>
      </>
    );
  }
  if (!site || !lists) {
    return (
      <>
        <TopBar active="news" />
        <main className="p-6 text-[14px] text-[#5A6170]">불러오는 중…</main>
      </>
    );
  }

  const { kinds, notices, updates, buckets, newZones } = lists;
  const maxBucket = Math.max(1, ...buckets.map((b) => b.count));

  return (
    <div className="min-h-screen bg-[#F4F5F7]">
      <TopBar active="news" />
      <div className="mx-auto flex max-w-[1360px] flex-col gap-5 px-5 py-7">
        <div className="flex flex-wrap items-end justify-between gap-6">
          <div>
            <h1 className="m-0 text-[28px] font-extrabold">서울 정비구역 {site.zones.length}곳, 지금 어느 단계인가</h1>
            <p className="m-0 mt-1.5 text-[14px] text-[#5A6170]">
              재개발 {kinds.redev} · 재건축 {kinds.rebuild} · 모아타운 {kinds.moatown} · 신통기획 {kinds.sintong} — 공식 자료 {site.officialAsOf} 기준, 그 뒤 고시로 확인된 변경 포함
            </p>
          </div>
          <form onSubmit={onSubmit} className="flex h-11 w-[420px] max-w-full items-center gap-2 rounded-[10px] border border-[#D5D8DE] bg-white px-3.5">
            <input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="구역 · 동 · 역 이름으로 찾기"
              className="min-w-0 flex-1 bg-transparent text-[14px] outline-none"
            />
          </form>
        </div>

        <div className="flex flex-wrap items-start gap-5">
          <Panel title="고시 소식" note="서울시 시보 · 언론 · 영상 — 1차 출처 대조 판정 표시">
            <ul className="m-0 list-none p-0">
              {notices.map((it) => {
                const v = VERDICT_STYLE[it.verdict];
                return (
                  <li key={it.id} className="flex flex-col gap-1 border-b border-[#EEF0F3] py-3">
                    <span className="flex items-center gap-2 text-[12px] text-[#5A6170]">
                      <span className="rounded px-1.5 py-px font-bold" style={{ color: v.fg, background: v.bg }}>{v.label}</span>
                      {it.published} · {it.publisher}{it.type === "video" ? " · 영상" : ""}
                    </span>
                    <a href={it.url} target="_blank" rel="noopener noreferrer" className="text-[14px] text-[#1F5BD6]">
                      {it.title}
                    </a>
                  </li>
                );
              })}
            </ul>
          </Panel>

          <Panel title="최근 진행 구역" note="고시로 확인된 단계 변경">
            <ul className="m-0 list-none p-0">
              {updates.map((z) => (
                <li key={z.id} className="flex items-center justify-between gap-3 border-b border-[#EEF0F3] py-3">
                  <Link href={`/?zone=${encodeURIComponent(z.id)}`} className="flex min-w-0 flex-col gap-1 text-[#1B1F27] no-underline">
                    <b className="text-[15px]">{z.name}</b>
                    <span className="text-[12px] text-[#5A6170]">{z.sgg} · {KIND_LABEL[z.kind]}</span>
                  </Link>
                  <span className="flex flex-none flex-col items-end gap-1 text-[12px] text-[#5A6170]">
                    {z.update ? <StageBadge stage={z.update.stage} /> : null}
                    {z.update?.date}
                  </span>
                </li>
              ))}
            </ul>
          </Panel>

          <Panel title="대지 평당가 구간별 구역" note="연립·다세대 최근 24개월 중앙값 · 거래 5건 이상">
            <ul className="m-0 list-none p-0">
              {buckets.map((b) => (
                <li key={b.label} className="flex flex-col gap-2 border-b border-[#EEF0F3] py-3">
                  <span className="flex items-baseline justify-between">
                    <b className="text-[15px]">{b.label}</b>
                    <span className="text-[13px] text-[#5A6170]">{b.count}구역</span>
                  </span>
                  <span className="h-1.5 w-full rounded bg-[#EEF0F3]">
                    <span className="block h-1.5 rounded bg-[#1F5BD6]" style={{ width: `${(b.count / maxBucket) * 100}%` }} />
                  </span>
                  <span className="text-[12px] leading-relaxed text-[#3A3F4A]">
                    {b.top.map((t) => `${t.name}(${t.sgg}) ${formatMan(t.ppp)}`).join(" · ") || "거래 자료 없음"}
                  </span>
                </li>
              ))}
            </ul>
          </Panel>
        </div>

        <section className="rounded-xl border border-[#E1E4E9] bg-white px-5 py-[18px]">
          <h2 className="m-0 text-[17px] font-extrabold">새로 생긴 구역 · 2026 하반기 결정고시</h2>
          <p className="m-0 mt-1 text-[13px] text-[#5A6170]">공식 자료 기준일 뒤 지정 — 서울시 시보에서 확인</p>
          <ul className="m-0 mt-2 grid list-none grid-cols-1 p-0 md:grid-cols-2">
            {newZones.map((z) => (
              <li key={z.id} className="flex items-center justify-between gap-3 border-b border-[#EEF0F3] py-3">
                <Link href={`/?zone=${encodeURIComponent(z.id)}`} className="flex min-w-0 flex-col gap-1 text-[#1B1F27] no-underline">
                  <b className="text-[15px]">{z.name}</b>
                  <span className="text-[12px] text-[#5A6170]">{z.sgg} · {z.newZone?.notice}</span>
                </Link>
                <span className="text-[12px] text-[#5A6170]">{newZoneDate(z).slice(5)}</span>
              </li>
            ))}
          </ul>
        </section>
        {/* 함께 보는 지도 (F18) · 출처 표기 (F19) */}
        <footer className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-[#E1E4E9] pt-4 text-[13px] text-[#5A6170]">
          <span>함께 보는 지도</span>
          <a href="https://seoul-rail-progress.vercel.app" target="_blank" rel="noopener noreferrer">
            수도권 철도 공사 현황 지도
          </a>
          <a href="https://sudogwon-onbid-web.50vibelog.workers.dev" target="_blank" rel="noopener noreferrer">
            수도권 공매 물건 지도
          </a>
          <span className="basis-full">
            자료: 서울 열린데이터광장(정비사업 추진현황 · 서울플랜+ 경계 · 실거래) · 국토교통부 실거래가 · 공공데이터포털 학교 위치 ·
            지하철 © OpenStreetMap 기여자(ODbL) · 서울시 시보
          </span>
        </footer>
      </div>
    </div>
  );
}

/** 세 칸 가운데 하나 (흰 카드 · 제목 · 설명) */
function Panel({ title, note, children }: { title: string; note: string; children: ReactNode }) {
  return (
    <section className="min-w-0 flex-[1_1_300px] rounded-xl border border-[#E1E4E9] bg-white px-5 py-[18px]">
      <h2 className="m-0 text-[17px] font-extrabold">{title}</h2>
      <p className="m-0 mt-1 text-[13px] text-[#5A6170]">{note}</p>
      <div className="mt-2">{children}</div>
    </section>
  );
}
