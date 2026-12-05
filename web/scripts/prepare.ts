// 빌드 전처리 입출력: 파이프라인 원본(../data)과 철도 · 공매 원격 자료를 읽어 public/data 에 쓴다.
// 실행: npm run prepare-data  (PREPARE_SOURCE_DIR 가 있으면 철도 · 공매 파일을 그 폴더에서 읽는다 — 시험용)
// 철도 · 공매를 받지 못해도 빌드는 실패하지 않는다 (F11): 해당 층만 null 로 두고 sources 에 사유를 남긴다.
import { existsSync } from "node:fs";
import { cp, mkdir, readFile, readdir, writeFile } from "node:fs/promises";
import path from "node:path";

import { buildSite, type FeedItem, type LinesJson, type RawItem, type RawStation, type RawTradesIndex, type RawZone, type SectionsGeojson, type SiteInputs } from "../src/lib/prepare";
import type { SiteData, SourceState } from "../src/lib/types";

const RAIL_BASE = "https://seoul-rail-progress.vercel.app/data/";
const ONBID_ITEMS_URL = "https://raw.githubusercontent.com/daehyub71/sudogwon-onbid/data/items.json";
const TIMEOUT_MS = 60_000;
// 실거래 파일은 main 에 없고 data 브랜치에만 있다 (D27) — 깃허브 연동 빌드(Cloudflare)에서는 여기서 받는다
const DATA_BRANCH_BASE = process.env.DATA_BRANCH_BASE ?? "https://raw.githubusercontent.com/daehyub71/seoul-redev-progress/data/";
const FETCH_CONCURRENCY = 16;

const WEB_ROOT = process.cwd();
const DATA_DIR = path.resolve(WEB_ROOT, "../data");
const OUT_DIR = path.resolve(WEB_ROOT, "public/data");

/** 원격 JSON 을 받는다. HTTP 200 이 아니거나 JSON 이 아니면 오류. */
async function fetchJson(url: string): Promise<unknown> {
  const res = await fetch(url, { signal: AbortSignal.timeout(TIMEOUT_MS) });
  if (res.status !== 200) throw new Error(`HTTP ${res.status}: ${url}`);
  return JSON.parse(await res.text());
}

/** 시험용 폴더에서 JSON 을 읽는다. */
async function readLocalJson(dir: string, name: string): Promise<unknown> {
  const text = await readFile(path.join(dir, name), "utf8");
  return JSON.parse(text);
}

/** 원본 파이프라인 JSON 을 읽는다 (없으면 빌드 실패 — 필수 자료). */
async function readDataJson<T>(name: string): Promise<T> {
  return JSON.parse(await readFile(path.join(DATA_DIR, name), "utf8")) as T;
}

/** 철도 세 파일을 받는다. 하나라도 실패하면 철도 층 전체를 null 로 둔다. */
async function loadRail(sourceDir: string | undefined): Promise<{ state: SourceState; value: { lines: LinesJson; stations: { new: RawStation[] }; sections: SectionsGeojson } | null }> {
  try {
    const get = (name: string) => (sourceDir ? readLocalJson(sourceDir, name) : fetchJson(RAIL_BASE + name));
    const [lines, stations, sections] = await Promise.all([get("lines.json"), get("stations.json"), get("sections.geojson")]);
    const st = stations as { new?: RawStation[] };
    if (!Array.isArray(st.new)) throw new Error("stations.json 에 new 배열이 없다");
    return {
      state: { ok: true },
      value: { lines: lines as LinesJson, stations: { new: st.new }, sections: sections as SectionsGeojson },
    };
  } catch (err) {
    return { state: { ok: false, note: `철도 자료를 받지 못함: ${errMsg(err)}` }, value: null };
  }
}

/** 공매 피드를 받는다. 배열이 아니면 실패로 본다. */
async function loadOnbid(sourceDir: string | undefined): Promise<{ state: SourceState; value: FeedItem[] | null }> {
  try {
    const feed = sourceDir ? await readLocalJson(sourceDir, "items.json") : await fetchJson(ONBID_ITEMS_URL);
    if (!Array.isArray(feed)) throw new Error("items.json 이 배열이 아니다");
    return { state: { ok: true }, value: feed as FeedItem[] };
  } catch (err) {
    return { state: { ok: false, note: `공매 자료를 받지 못함: ${errMsg(err)}` }, value: null };
  }
}

function errMsg(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

/** 파이프라인 파일을 그대로 public/data 로 복사한다. */
async function copyAsIs(names: string[]): Promise<void> {
  for (const name of names) await cp(path.join(DATA_DIR, name), path.join(OUT_DIR, name));
}

/** 실거래 파일(data/trades/*.json)을 public/data/trades 로 복사한다. 폴더가 없으면 경고 후 건너뛴다. */
async function copyTrades(): Promise<number> {
  const src = path.join(DATA_DIR, "trades");
  if (!existsSync(src)) {
    console.warn("경고: data/trades 폴더가 없어 실거래 파일을 복사하지 않는다 (구역 실거래 화면은 비어 보인다)");
    return 0;
  }
  const dst = path.join(OUT_DIR, "trades");
  await mkdir(dst, { recursive: true });
  const files = (await readdir(src)).filter((f) => f.endsWith(".json"));
  for (const f of files) await cp(path.join(src, f), path.join(dst, f));
  return files.length;
}

/**
 * 로컬 ../data 에 실거래 요약이 없으면(main 만 받은 빌드) data 브랜치에서 요약과 구역별 파일을 받아 채운다.
 * 받지 못하면 경고만 남긴다 — 실거래 화면만 비고 빌드는 계속한다.
 */
async function ensureTradesFromDataBranch(): Promise<void> {
  if (existsSync(path.join(DATA_DIR, "trades_index.json"))) return;
  try {
    const index = (await fetchJson(DATA_BRANCH_BASE + "trades_index.json")) as RawTradesIndex;
    await writeFile(path.join(DATA_DIR, "trades_index.json"), JSON.stringify(index), "utf8");
    const dir = path.join(DATA_DIR, "trades");
    await mkdir(dir, { recursive: true });
    const ids = Object.keys(index.zones);
    let got = 0;
    for (let i = 0; i < ids.length; i += FETCH_CONCURRENCY) {
      const batch = ids.slice(i, i + FETCH_CONCURRENCY);
      const results = await Promise.all(
        batch.map(async (id) => {
          const res = await fetch(`${DATA_BRANCH_BASE}trades/${encodeURIComponent(id)}.json`, { signal: AbortSignal.timeout(TIMEOUT_MS) });
          if (res.status !== 200) return 0; // 구역 파일이 없는 구역(거래는 요약만)도 있다
          await writeFile(path.join(dir, `${id}.json`), await res.text(), "utf8");
          return 1;
        }),
      );
      got += results.reduce<number>((a, b) => a + b, 0);
    }
    console.log(`data 브랜치에서 실거래 요약 1 · 구역 파일 ${got}개를 받음`);
  } catch (e) {
    console.warn(`경고: data 브랜치 실거래를 받지 못함 — ${String(e)}`);
  }
}

async function main(): Promise<void> {
  const sourceDir = process.env.PREPARE_SOURCE_DIR || undefined;
  await mkdir(OUT_DIR, { recursive: true });
  await ensureTradesFromDataBranch();

  const zones = await readDataJson<{ official_as_of: string; zones: RawZone[] }>("zones.json");
  const geojson = await readDataJson<{ features: { properties: { id: string } | null; geometry: { type: string; coordinates: unknown } | null }[] }>("zones.geojson");
  const items = await readDataJson<{ items: RawItem[] }>("items.json");
  const subway = await readDataJson<{ features: never[] }>("subway.geojson");
  // 소규모 정비 (F32): 파일이 없으면 빈 목록 — 빌드는 실패하지 않는다
  const smallZones = existsSync(path.join(DATA_DIR, "small_zones.json"))
    ? (await readDataJson<{ zones: RawZone[] }>("small_zones.json")).zones
    : [];
  const smallGeojson = existsSync(path.join(DATA_DIR, "small_zones.geojson"))
    ? await readDataJson<SiteInputs["geojson"]>("small_zones.geojson")
    : null;
  if (smallZones.length === 0) console.warn("안내: data/small_zones.json 이 없어 소규모 정비는 0곳으로 빌드한다");
  const tradesIndex: RawTradesIndex | null = existsSync(path.join(DATA_DIR, "trades_index.json"))
    ? await readDataJson<RawTradesIndex>("trades_index.json")
    : null;
  if (tradesIndex === null) console.warn("경고: data/trades_index.json 이 없어 구역 실거래 값을 비운다");

  const noCenter = zones.zones.filter((z) => z.center === null).length;
  if (noCenter > 0) console.warn(`경고: 중심 좌표가 없는 구역 ${noCenter}곳은 지도에서 뺀다`);

  const rail = await loadRail(sourceDir);
  const onbid = await loadOnbid(sourceDir);

  const site: SiteData = buildSite({
    builtAt: new Date().toISOString(),
    zones,
    geojson,
    smallZones,
    smallGeojson,
    tradesIndex,
    items,
    subway,
    rail: rail.value,
    onbidFeed: onbid.value,
    sources: { rail: rail.state, onbid: onbid.state },
  });

  await copyAsIs(["zones.geojson", "subway.geojson", "schools.json", "metro.json"]);
  if (smallGeojson !== null) await copyAsIs(["small_zones.geojson"]);
  const tradeFiles = await copyTrades();

  const json = JSON.stringify(site);
  await writeFile(path.join(OUT_DIR, "site.json"), json, "utf8");

  const mb = (Buffer.byteLength(json, "utf8") / 1024 / 1024).toFixed(2);
  const withRail = site.zones.filter((z) => z.nearRail !== null).length;
  console.log(
    `site.json: 구역 ${site.zones.length} · 소규모 ${site.small.length} · 소식 ${site.items.length} · 역 ${site.railStations?.length ?? "없음"} · 노선 구간 ${site.railLines?.length ?? "없음"} · 공매 ${site.onbid?.length ?? "없음"} · 실거래 파일 ${tradeFiles} · 근처 철도 ${withRail} · ${mb} MB`,
  );
  console.log(`sources: rail ${site.sources.rail.ok ? "ok" : `실패(${site.sources.rail.note})`} · onbid ${site.sources.onbid.ok ? "ok" : `실패(${site.sources.onbid.note})`}`);
}

main().catch((err: unknown) => {
  console.error(`prepare-data 실패: ${errMsg(err)}`);
  process.exit(1);
});
