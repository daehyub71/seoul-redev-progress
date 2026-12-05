"use client";
// 걸러 보기 칩 — 데스크톱은 한 줄 칩 · 휴대폰은 네 단추와 아래로 펼치는 목록. 상태는 주소창 쿼리가 쥔다.
import { useEffect, useRef, useState, type ReactNode } from "react";

import { GROUP_LABEL, KIND_LABEL } from "@/lib/format";
import { KIND_KEYS, LAYER_KEYS, PPP_BANDS, type LayerKey, type MapFilter } from "@/lib/filter";
import type { Kind, StageGroup } from "@/lib/types";

/** 레이어 칩 이름 */
const LAYER_LABEL: Record<LayerKey, string> = {
  subway: "지하철",
  rail: "새 철도 노선",
  school: "학교",
  onbid: "공매 물건",
  small: "소규모 정비",
};

interface FilterBarProps {
  filter: MapFilter;
  onChange: (patch: Partial<MapFilter>) => void;
  /** 새 철도 노선 자료를 받았는가 */
  railOk: boolean;
  /** 공매 물건 자료를 받았는가 */
  onbidOk: boolean;
}

/** 목록에서 항목을 넣거나 뺀다 (원래 순서를 지킨다) */
function toggleIn<T extends string | number>(list: T[], item: T, order: readonly T[]): T[] {
  return order.filter((x) => (x === item ? !list.includes(x) : list.includes(x)));
}

/** 칩 한 개 — 선택 · 꺼짐 모양 */
function Chip({
  selected,
  disabled,
  title,
  onClick,
  children,
}: {
  selected: boolean;
  disabled?: boolean;
  title?: string;
  onClick: () => void;
  children: ReactNode;
}) {
  const tone = selected
    ? "border-[#1F5BD6] bg-[#EAF1FF] font-bold text-[#1F5BD6]"
    : "border-[#D5D8DE] bg-white text-[#3A3F4A]";
  return (
    <button
      type="button"
      aria-pressed={selected}
      disabled={disabled}
      title={title}
      onClick={onClick}
      className={`h-[34px] shrink-0 whitespace-nowrap rounded-[17px] border px-3 text-[13px] disabled:cursor-not-allowed disabled:opacity-40 ${tone}`}
    >
      {children}
    </button>
  );
}

/** 아래로 펼치는 목록 단추 — 바깥을 누르면 접힌다 */
function Pop({ label, children }: { label: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [open]);
  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className="h-[34px] shrink-0 whitespace-nowrap rounded-[17px] border border-[#D5D8DE] bg-white px-3 text-[13px] text-[#3A3F4A]"
      >
        {label}
      </button>
      {open ? (
        <div className="absolute left-0 top-[40px] z-[1200] min-w-[190px] rounded-lg bg-white p-2 text-[13px] shadow-[0_2px_8px_rgba(0,0,0,.18)]">
          {children}
        </div>
      ) : null}
    </div>
  );
}

/** 여러 개 고르기 줄 */
function CheckRow({ checked, disabled, label, onChange }: { checked: boolean; disabled?: boolean; label: string; onChange: () => void }) {
  return (
    <label className="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 hover:bg-[#F1F3F6] disabled:opacity-40">
      <input type="checkbox" checked={checked} disabled={disabled} onChange={onChange} />
      {label}
    </label>
  );
}

/** 대지 평당가 구간 — 하나만 고른다 */
function PppRadio({ band, onPick }: { band: number; onPick: (b: number) => void }) {
  return (
    <>
      {PPP_BANDS.map((b, i) => (
        <label key={b.label} className="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 hover:bg-[#F1F3F6]">
          <input type="radio" name="ppp" checked={band === i} onChange={() => onPick(i)} />
          {b.label}
        </label>
      ))}
    </>
  );
}

/** 단계 묶음 고르기 (5묶음) */
function StageChecks({ groups, onChange }: { groups: StageGroup[]; onChange: (g: StageGroup[]) => void }) {
  return (
    <>
      {GROUP_LABEL.map((label, i) => {
        const g = i as StageGroup;
        return (
          <CheckRow
            key={label}
            label={label}
            checked={groups.includes(g)}
            onChange={() => onChange(toggleIn<number>(groups, g, [0, 1, 2, 3, 4]) as StageGroup[])}
          />
        );
      })}
    </>
  );
}

/** 유형 고르기 */
function KindChecks({ kinds, onChange }: { kinds: Kind[]; onChange: (k: Kind[]) => void }) {
  return (
    <>
      {KIND_KEYS.map((k) => (
        <CheckRow key={k} label={KIND_LABEL[k]} checked={kinds.includes(k)} onChange={() => onChange(toggleIn(kinds, k, KIND_KEYS))} />
      ))}
    </>
  );
}

/** 레이어 고르기 — 자료를 못 받은 것은 꺼 둔다 */
function LayerChecks({ filter, railOk, onbidOk, onChange }: Omit<FilterBarProps, "onChange"> & { onChange: (l: LayerKey[]) => void }) {
  const off = (l: LayerKey) => (l === "rail" && !railOk) || (l === "onbid" && !onbidOk);
  return (
    <>
      {LAYER_KEYS.map((l) => (
        <CheckRow
          key={l}
          label={off(l) ? `${LAYER_LABEL[l]} · 자료를 받지 못함` : LAYER_LABEL[l]}
          checked={filter.layers.includes(l)}
          disabled={off(l)}
          onChange={() => onChange(toggleIn(filter.layers, l, LAYER_KEYS))}
        />
      ))}
    </>
  );
}

/** 데스크톱 칩 줄 (유형 칩 · 단계 · 평당가 · 오른쪽 레이어 칩) */
export function DesktopChips({ filter, onChange, railOk, onbidOk }: FilterBarProps) {
  const stageText = filter.groups.length === GROUP_LABEL.length ? "단계 전체 ▾" : `단계 ${filter.groups.length}개 ▾`;
  const pppText = `${filter.pppBand === 0 ? "대지 평당가" : PPP_BANDS[filter.pppBand].label} ▾`;
  const layerChip = (l: LayerKey) => {
    const off = (l === "rail" && !railOk) || (l === "onbid" && !onbidOk);
    return (
      <span key={l} className="flex items-center gap-2">
        <Chip
          selected={filter.layers.includes(l)}
          disabled={off}
          title={off ? "자료를 받지 못함" : undefined}
          onClick={() => onChange({ layers: toggleIn(filter.layers, l, LAYER_KEYS) })}
        >
          {LAYER_LABEL[l]}
        </Chip>
        {off ? <span className="text-[11px] text-[#B3261E]">자료를 받지 못함</span> : null}
      </span>
    );
  };
  return (
    <>
      {KIND_KEYS.map((k) => (
        <Chip key={k} selected={filter.kinds.includes(k)} onClick={() => onChange({ kinds: toggleIn(filter.kinds, k, KIND_KEYS) })}>
          {KIND_LABEL[k]}
        </Chip>
      ))}
      <span className="mx-1 h-[22px] w-px bg-[#D5D8DE]" />
      <Pop label={stageText}>
        <StageChecks groups={filter.groups} onChange={(groups) => onChange({ groups })} />
      </Pop>
      <Pop label={pppText}>
        <PppRadio band={filter.pppBand} onPick={(pppBand) => onChange({ pppBand })} />
      </Pop>
      <span className="ml-auto flex flex-wrap items-center gap-2 text-[13px] text-[#3A3F4A]">
        레이어
        {LAYER_KEYS.map(layerChip)}
      </span>
    </>
  );
}

/** 휴대폰 칩 줄 — 유형 · 단계 · 평당가 · 레이어 네 단추 */
export function MobileChips({ filter, onChange, railOk, onbidOk }: FilterBarProps) {
  return (
    <div className="flex items-start gap-2">
      <Pop label={`유형 ${filter.kinds.length}`}>
        <KindChecks kinds={filter.kinds} onChange={(kinds) => onChange({ kinds })} />
      </Pop>
      <Pop label="단계">
        <StageChecks groups={filter.groups} onChange={(groups) => onChange({ groups })} />
      </Pop>
      <Pop label="평당가">
        <PppRadio band={filter.pppBand} onPick={(pppBand) => onChange({ pppBand })} />
      </Pop>
      <Pop label="레이어">
        <LayerChecks filter={filter} railOk={railOk} onbidOk={onbidOk} onChange={(layers) => onChange({ layers })} />
      </Pop>
    </div>
  );
}
