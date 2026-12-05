// 판정 표식 (F16) — 확인됨 · 확인 중 · 공식 자료와 다름. 소식 · 영상 목록과 진행현황이 같이 쓴다.
import { VERDICT_STYLE } from "@/lib/format";
import type { Verdict } from "@/lib/types";

/**
 * 판정 한 개를 색 배지로 보인다.
 * @param props 판정 값
 */
export default function VerdictBadge({ verdict }: { verdict: Verdict }) {
  const style = VERDICT_STYLE[verdict];
  return (
    <span className="whitespace-nowrap rounded px-1.5 py-0.5 text-[11px] font-medium" style={{ color: style.fg, background: style.bg }}>
      {style.label}
    </span>
  );
}
