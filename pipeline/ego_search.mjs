// 유튜브 검색 화면에서 후보를 읽는다 (SPEC B2 v2.2). 작업 파일 경로는 pipeline/ego.py 가 채운다.
const fs = await import("node:fs/promises");
const job = JSON.parse(await fs.readFile(__JOB__, "utf8"));
const save = (doc) => fs.writeFile(job.out, JSON.stringify(doc));
const BLOCKED = /accounts\.google\.com|consent\.(youtube|google)\.com|google\.com\/sorry/;
const task = await taskSpace(job.space);
let handedOff = false;
let expired = false;
async function run() {
  const page = (await task.pages())[0] ?? (await task.newPage());
  const query = encodeURIComponent(job.query);
  // sp=EgIIBA== : 업로드 날짜 "이번 달"
  await page.goto(`https://www.youtube.com/results?search_query=${query}&sp=EgIIBA%253D%253D`, { timeout: 40000 });
  if (BLOCKED.test(await page.url())) return { blocked: "유튜브가 로그인·사람 확인 화면을 띄웠다" };
  await page.waitForFunction(() => !!window.ytInitialData?.contents, undefined, { timeout: 20000 });
  const rows = await page.evaluate(() => {
    const text = (x) => x?.simpleText ?? (x?.runs || []).map((r) => r.text).join("");
    const out = [];
    const walk = (o) => {
      if (!o || typeof o !== "object") return;
      const v = o.videoRenderer;
      if (v?.videoId) {
        out.push({
          id: v.videoId,
          title: text(v.title),
          channel: text(v.ownerText),
          when: text(v.publishedTimeText),
          description: (v.detailedMetadataSnippets || []).map((s) => text(s.snippetText)).join(" "),
        });
        return;
      }
      for (const k of Object.keys(o)) walk(o[k]);
    };
    walk(window.ytInitialData.contents);
    return out;
  });
  // "이번 달"에도 오래된 영상이 섞인다 — 몇 개월·몇 년 전인 것은 영상 화면을 열지 않고 뺀다
  const recent = rows.filter((r) => r.when && !/(개월|년) 전|months? ago|years? ago/.test(r.when));
  const videos = [];
  for (const row of recent.slice(0, job.max)) {
    if (expired) return { error: "제한 시간을 넘겼다" };
    const res = await page.fetch(`/watch?v=${encodeURIComponent(row.id)}`, { timeout: 20000 });
    const m = res.ok ? res.body.match(/"(?:publishDate|uploadDate)":"([^"]+)"/) : null;
    if (m) videos.push({ ...row, published: m[1] });
  }
  if (recent.length && !videos.length) return { error: "게시일을 하나도 읽지 못했다" };
  return { videos };
}
let timer;
try {
  const limit = new Promise((resolve) => {
    timer = setTimeout(() => {
      expired = true;
      resolve({ error: "제한 시간을 넘겼다" });
    }, job.limit_ms);
  });
  const result = await Promise.race([run(), limit]);
  if (result.blocked) {
    handedOff = true;
    await task.handOff();
  }
  await save(result);
} catch (e) {
  await save({ error: String(e?.message ?? e).slice(0, 200) });
} finally {
  clearTimeout(timer);
  if (!handedOff) await task.finish({ keep: [] });
}
