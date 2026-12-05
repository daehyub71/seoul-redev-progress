"use client";
// 구역 비교 화면 (F30) — 주소창 ids 를 먼저 쓰고, 없으면 저장된 목록을 쓴다. 최대 4곳.
import Link from "next/link";
import { useMemo, useState } from "react";

import TopBar from "@/components/TopBar";
import {
  addId,
  compareRows,
  findZoneByQuery,
  MAX_COMPARE,
  parseIds,
  readStoredIds,
  removeId,
  writeStoredIds,
  zoneLabel,
  compareHref,
} from "@/lib/compare";
import { GROUP_COLOR } from "@/lib/format";
import { useSite } from "@/lib/useSite";

/** 주소창 ids 가 있으면 그것, 없으면 저장된 목록. 브라우저에서만 부른다. */
function initialIds(): string[] {
  const fromUrl = parseIds(window.location.search);
  return fromUrl.length > 0 ? fromUrl : readStoredIds();
}

/** 비교 화면 본문. 주소창 ids · 저장소 · 구역 목록을 맞춰 표를 그린다. */
export default function ComparePage() {
  const { data, error } = useSite();
  // 서버에는 주소창 · 저장소가 없으므로 null (화면은 자료가 올 때까지 「불러오는 중」이라 두 쪽 그림이 같다)
  const [ids, setIds] = useState<string[] | null>(() => (typeof window === "undefined" ? null : initialIds()));
  const [adding, setAdding] = useState(false);
  const [query, setQuery] = useState("");
  const [notice, setNotice] = useState<string | null>(null);

  /** 목록을 바꾸면 주소창 · 저장소를 함께 고친다. */
  function commit(next: string[]) {
    setIds(next);
    writeStoredIds(next);
    window.history.replaceState(null, "", compareHref(next));
  }

  const zones = useMemo(() => {
    if (!data || !ids) return [];
    const byId = new Map(data.zones.map((z) => [z.id, z]));
    return ids.map((id) => byId.get(id)).filter((z): z is NonNullable<typeof z> => Boolean(z));
  }, [data, ids]);

  const rows = useMemo(() => compareRows(zones), [zones]);

  if (error) {
    return (
      <>
        <TopBar />
        <main className="p-6 text-sm text-[#B3261E]">자료를 불러오지 못했다: {error}</main>
      </>
    );
  }

  if (!data || !ids) {
    return (
      <>
        <TopBar />
        <main className="p-6 text-sm text-[#5A6170]">불러오는 중</main>
      </>
    );
  }

  const full = ids.length >= MAX_COMPARE;

  function submitAdd(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!data || !ids) return;
    const zone = findZoneByQuery(data.zones, query);
    if (!zone) {
      setNotice("목록에서 구역을 고른다. 이름이 같은 구역은 「이름 · 구」로 고른다.");
      return;
    }
    if (full && !ids.includes(zone.id)) {
      setNotice(`최대 ${MAX_COMPARE}곳까지 비교한다. 한 곳을 빼고 추가한다.`);
      return;
    }
    commit(addId(ids, zone.id));
    setQuery("");
    setNotice(null);
    setAdding(false);
  }

  return (
    <>
      <TopBar />
      <main className="flex flex-col gap-3.5 bg-[#F4F5F7] px-4 py-6 md:px-8">
        <div className="mx-auto flex w-full max-w-[1200px] flex-col gap-3.5">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div>
              <h1 className="m-0 text-2xl font-extrabold text-[#1B1F27]">구역 비교 · {zones.length}곳</h1>
              <p className="m-0 mt-1 text-[13px] text-[#5A6170]">
                최대 {MAX_COMPARE}곳 · 구역 상세의 「비교에 담기」로 추가 · 주소창에 담겨 링크로 공유
              </p>
            </div>
            <button
              type="button"
              onClick={() => {
                setAdding((v) => !v);
                setNotice(null);
              }}
              aria-expanded={adding}
              className="h-10 rounded-lg border border-[#D5D8DE] bg-white px-4 text-sm text-[#1B1F27] hover:bg-[#F4F5F7]"
            >
              + 구역 추가
            </button>
          </div>

          {adding ? (
            <form onSubmit={submitAdd} className="flex flex-wrap items-center gap-2 rounded-xl border border-[#E1E4E9] bg-white p-3">
              <label htmlFor="compare-add" className="text-[13px] text-[#3A3F4A]">
                구역 이름
              </label>
              <input
                id="compare-add"
                list="compare-zone-options"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="예: 상도15 · 동작구"
                className="h-10 min-w-0 flex-1 rounded-lg border border-[#D5D8DE] px-3 text-sm"
              />
              <datalist id="compare-zone-options">
                {data.zones
                  .filter((z) => !ids.includes(z.id))
                  .map((z) => (
                    <option key={z.id} value={zoneLabel(z)} />
                  ))}
              </datalist>
              <button type="submit" className="h-10 rounded-lg bg-[#1F5BD6] px-4 text-sm font-bold text-white">
                추가
              </button>
            </form>
          ) : null}
          {notice ? <p className="m-0 text-[13px] text-[#B3261E]">{notice}</p> : null}

          {zones.length === 0 ? (
            <p className="m-0 rounded-xl border border-dashed border-[#C3C8D1] bg-white p-5 text-sm text-[#5A6170]">
              비교할 구역이 없다. 지도에서 구역을 고르고 「비교에 담기」를 누르거나, 위의 「+ 구역 추가」를 쓴다.
            </p>
          ) : (
            <div className="overflow-x-auto rounded-xl border border-[#E1E4E9] bg-white">
              <table className="w-full border-collapse">
                <thead>
                  <tr>
                    <th scope="col" className="w-[180px] border-b-2 border-[#1B1F27]" />
                    {zones.map((z) => (
                      <th key={z.id} scope="col" className="min-w-[220px] border-b-2 border-[#1B1F27] p-3.5 text-left align-top">
                        <span className="flex items-center justify-between gap-2">
                          <Link href={`/?zone=${encodeURIComponent(z.id)}`} className="text-lg font-extrabold text-[#1F5BD6] hover:underline">
                            {z.name}
                          </Link>
                          <button
                            type="button"
                            aria-label={`${z.name} 빼기`}
                            onClick={() => commit(removeId(ids, z.id))}
                            className="flex h-[30px] w-[30px] shrink-0 items-center justify-center rounded text-[15px] text-[#3A3F4A] hover:bg-[#F4F5F7]"
                          >
                            ✕
                          </button>
                        </span>
                        <span className="block text-xs font-normal text-[#5A6170]">{z.sgg}</span>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr key={row.key}>
                      <th scope="row" className="whitespace-nowrap border-b border-[#EEF0F3] p-3 text-left text-[13px] font-medium text-[#5A6170]">
                        {row.label}
                      </th>
                      {row.cells.map((cell, i) => (
                        <td key={zones[i].id} className={`border-b border-[#EEF0F3] p-3 text-sm ${cell.bold ? "font-bold" : ""}`}>
                          {cell.badge ? (
                            <span className="mr-1.5 whitespace-nowrap rounded px-1.5 py-0.5 text-xs text-white" style={{ background: GROUP_COLOR[cell.group ?? 0] }}>
                              {cell.badge}
                            </span>
                          ) : null}
                          {cell.text}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <p className="m-0 text-xs text-[#5A6170]">
            공식 자료 {data.officialAsOf} 기준 · 실거래 {data.tradesAsOf}까지 · 거래 5건 미만 구간은 —
          </p>
        </div>
      </main>
    </>
  );
}
