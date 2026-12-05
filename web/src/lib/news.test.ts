import { describe, expect, it } from "vitest";

import { kindCounts, newZoneDate, newZoneRows, priceBuckets, recentNotices, recentUpdates, searchHref } from "./news";
import type { Item, Zone } from "./types";

function item(id: string, published: string | null): Item {
  return {
    id, zoneId: "z", type: "news", title: id, publisher: "p", published, url: "https://x", verdict: "confirmed",
    claim: "", primaryUrl: null, checkedOn: null,
  };
}

function zone(id: string, extra: Partial<Zone> = {}): Zone {
  return { id, name: `구역${id}`, sgg: "마포구", kind: "redev", stage: "planned", ...extra } as unknown as Zone;
}

const ppp = (median: number) => ({ landPpp: { old31: { median, n: 9 }, new10: null, mid11_30: null, detached: null } });

describe("recentNotices", () => {
  it("drops unpublished items and sorts newest first, limited", () => {
    const items = [item("a", "2026-11-01"), item("b", null), item("c", "2026-12-01"), item("d", "2026-11-20")];
    expect(recentNotices(items, 2).map((i) => i.id)).toEqual(["c", "d"]);
  });
});

describe("recentUpdates", () => {
  it("keeps zones with an update, newest update first", () => {
    const zones = [
      zone("a", { update: { stage: "designated", date: "2026-07-02", sourceUrl: "", checkedOn: "" } }),
      zone("b"),
      zone("c", { update: { stage: "committee", date: "2026-11-26", sourceUrl: "", checkedOn: "" } }),
    ];
    expect(recentUpdates(zones, 8).map((z) => z.id)).toEqual(["c", "a"]);
  });
});

describe("newZoneRows", () => {
  it("uses the first stage date and sorts newest first", () => {
    const zones = [
      zone("a", { dates: { designated: "2026-10-29" }, newZone: { notice: "n", sourceUrl: "", checkedOn: "2026-12-05", basis: "release" } }),
      zone("b", { dates: { notified: "2026-11-26" }, newZone: { notice: "n", sourceUrl: "", checkedOn: "2026-12-05", basis: "release" } }),
      zone("c"),
    ];
    expect(newZoneRows(zones).map((z) => z.id)).toEqual(["b", "a"]);
    expect(newZoneDate(zones[0])).toBe("2026-10-29");
  });

  it("leaves out sintong candidates (not a decision notice)", () => {
    const nz = { notice: "n", sourceUrl: "", checkedOn: "2026-12-05", basis: "release" as const };
    const zones = [
      zone("a", { dates: { designated: "2026-10-29" }, newZone: nz }),
      zone("s", { kind: "sintong", stage: "selected", dates: { selected: "2026-11-12" }, newZone: nz }),
    ];
    expect(newZoneRows(zones).map((z) => z.id)).toEqual(["a"]);
  });
});

describe("priceBuckets", () => {
  it("groups by median price with top 3 by price desc and skips zones without price", () => {
    const zones = [
      zone("a", { trades: ppp(4967) } as Partial<Zone>),
      zone("b", { trades: ppp(4801) } as Partial<Zone>),
      zone("c", { trades: ppp(4880) } as Partial<Zone>),
      zone("d", { trades: ppp(4000) } as Partial<Zone>),
      zone("e", { trades: ppp(12000) } as Partial<Zone>),
      zone("f"),
      zone("g", { trades: ppp(34400) } as Partial<Zone>),
    ];
    const [low, mid, high, top] = priceBuckets(zones);
    expect(low.count).toBe(4);
    expect(low.top.map((t) => t.zoneId)).toEqual(["a", "c", "b"]);
    expect(mid.count).toBe(0);
    expect(high.count).toBe(1);
    expect(top.count).toBe(1);
    expect(top.top[0]).toEqual({ zoneId: "g", name: "구역g", sgg: "마포구", ppp: 34400 });
  });
});

describe("searchHref", () => {
  it("builds a home link with the trimmed query", () => {
    expect(searchHref("  홍제 4구역 ")).toBe("/?q=%ED%99%8D%EC%A0%9C%204%EA%B5%AC%EC%97%AD");
  });
});

describe("kindCounts — 소규모 정비는 세지 않는다 (F32)", () => {
  it("큰 구역 종류만 센다", () => {
    const zones = [zone("a"), zone("b", { kind: "small" }), zone("c", { kind: "moatown" })];
    expect(kindCounts(zones)).toEqual({ redev: 1, rebuild: 0, sintong: 0, moatown: 1 });
  });
});
