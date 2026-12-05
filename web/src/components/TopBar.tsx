import Link from "next/link";
import type { ReactNode } from "react";

/** 상단 메뉴 항목. 경로는 정적 내보내기에 맞춰 끝에 / 를 붙인다. */
export const NAV_ITEMS = [
  { key: "map", label: "지도", href: "/" },
  { key: "metro", label: "노선도", href: "/metro/" },
  { key: "news", label: "소식", href: "/news/" },
] as const;

export type NavKey = (typeof NAV_ITEMS)[number]["key"];

interface TopBarProps {
  /** 현재 화면의 메뉴 항목 */
  active?: NavKey;
  /** 화면별 항목 (예: 검색 상자) — 제목 옆 */
  children?: ReactNode;
  /** 오른쪽 끝 글자 (예: 기준 날짜) */
  right?: ReactNode;
}

/**
 * 모든 화면 위의 56px 상단 막대. 제목 · 메뉴 · 화면별 항목 · 오른쪽 글자 슬롯으로 이루어진다.
 * @param props 현재 메뉴 · 화면별 항목 · 오른쪽 글자
 */
export default function TopBar({ active, children, right }: TopBarProps) {
  return (
    <header className="flex h-14 items-center gap-6 border-b border-[#E1E4E9] bg-white px-5">
      <span className="whitespace-nowrap text-[18px] font-extrabold text-[#1B1F27]">서울 정비사업 지도</span>
      <nav className="flex h-full items-stretch gap-4">
        {NAV_ITEMS.map((item) => {
          const isActive = item.key === active;
          return (
            <Link
              key={item.key}
              href={item.href}
              aria-current={isActive ? "page" : undefined}
              className={
                isActive
                  ? "flex items-center border-b-2 border-[#1F5BD6] px-1 font-bold text-[#1F5BD6]"
                  : "flex items-center border-b-2 border-transparent px-1 text-[#3A3F4A]"
              }
            >
              {item.label}
            </Link>
          );
        })}
      </nav>
      {children ? <div className="flex items-center gap-3">{children}</div> : null}
      {right ? <div className="ml-auto whitespace-nowrap text-sm text-[#3A3F4A]">{right}</div> : null}
    </header>
  );
}
