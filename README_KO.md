# 서울 정비사업 지도 (seoul-redev-progress)

[English](README.md)

서울의 재개발 · 재건축 · 신속통합기획 · 모아타운 구역이 지금 어느 단계인지, 구역 안 땅이 얼마에 거래됐는지, 주변에 무엇이 있는지(지하철 · 새 철도 노선 · 학교 · 공매 물건)를 한 지도에서 보여 준다.

켜고 끄는 레이어로 소규모 정비사업(가로주택 · 자율주택 · 소규모 재건축 · 재개발) 약 820곳을 경계 자료에서 더한다. 경계 자료에 아직 없는 신속통합기획 후보지는 대표 지번 점으로 싣는다 — 서울시 보도자료로 확인한 24곳, 정비사업 정보몽땅 목록에만 있는 13곳은 「확인 필요」로 표시한다.

**사이트:** https://seoul-redev-progress.50vibelog.workers.dev

![지도판](docs/images/screen-map.png)

## 기능

- **지도판** — 공식 경계로 그린 약 730개 구역을 단계 묶음(후보 · 지정 · 조합·인가 · 관리처분 · 착공) 색으로 칠한다. 라벨 상자에 유형 · 단계 · 대지 평당가.
- **노선도판** — 운영 중 지하철을 직선 · 45°로 펴 그리고, 역마다 500m · 900m 안 구역을 붙인다.
- **구역 상세**
  - 실거래 탭: 연식별 대지 평당가(최근 24개월 중앙값), 2006년부터 연도별 추이, 지번이 나오는 거래 목록(해제 거래는 취소선, 건물명 · 동 · 호는 싣지 않음).
  - 진행현황 탭: 공식 자료의 단계 타임라인과, 그 뒤 서울시 시보 고시로 확인된 변경(출처 링크 포함).
- **소식** — 고시 · 언론 · 영상. 1차 출처와 손으로 대조해 「확인됨 · 확인 중 · 공식 자료와 다름」으로 표시.
- **비교** — 구역 4곳까지 나란히. 고른 구역은 주소창에 남는다.
- **레이어** — 운영 중 지하철, 새 철도 노선([seoul-rail-progress](https://seoul-rail-progress.vercel.app)), 학교, 공매 물건([sudogwon-onbid](https://github.com/daehyub71/sudogwon-onbid)).

| 노선도판 | 소식 |
|---|---|
| ![노선도판](docs/images/screen-metro.png) | ![소식](docs/images/screen-news.png) |

## 자료를 믿을 수 있게

- 단계 값은 공식 자료(서울 열린데이터광장)이거나, 그 뒤 서울시 · 구청 고시로 확인된 변경만 쓴다. 소식 · 영상은 단계를 바꾸지 않는다.
- 공식 자료 기준일을 늘 표시하고, 그 뒤 확인된 변경은 고시 링크와 함께 따로 보인다.

## 자료 출처

| 자료 | 출처 | 이용 조건 |
|---|---|---|
| 정비사업 추진현황 (엑셀) | 서울 열린데이터광장 OA-22856 | 제한 없음 |
| 구역 경계 (SHP) | 서울 열린데이터광장 OA-22712 (서울플랜+) | 제한 없음 · 참고 자료 |
| 부동산 실거래 2024년~ | 서울 열린데이터광장 OA-21275 | 제한 없음 |
| 부동산 실거래 2006~2023년 | 국토교통부 실거래가 오픈API (공공데이터포털) | 제한 없음 |
| 지하철 노선 · 역 | OpenStreetMap 기여자 | ODbL |
| 학교 위치 | 공공데이터포털 15021148 | 제한 없음 |
| 고시 | 서울시 시보 (news.seoul.go.kr/citybuild) | 공식 고시 |

원본 내려받기는 저장소 밖(`~/.cache/seoul-redev-progress/`)에 둔다. 화면용 실거래 파일은 `data` 브랜치에 커밋 하나로 덮어쓴다.

## 기술 스택

- 파이프라인: Python 3.11+ 표준 라이브러리 · pytest · ruff · mypy
- 웹: Next.js 16 (정적 내보내기) · TypeScript strict · Tailwind CSS 4 · react-leaflet 5 · supercluster · Vitest
- 주간 실행: 맥 launchd (금요일 10:00)
- 서버 · DB 없음

## 로컬 실행

```bash
# 파이프라인 (.env.local 에 SEOUL_OPENAPI_KEY · DATA_GO_KR_KEY 필요)
python3 -m venv venv && venv/bin/pip install -r requirements-dev.txt
venv/bin/python -m pipeline.fetch
venv/bin/python -m pipeline.zones
venv/bin/python -m pipeline.build

# 웹
cd web
npm install
npm run build      # prepare-data(철도 · 공매 자료 받기) 뒤 next build
npm run dev
```

검증: `scripts/verify.sh all` (린트 · 타입 · 테스트 · 자료 검사 · 웹 빌드).

## 구조

```
pipeline/   수집 · 맞춤 · 팩트체크 기록 · 실거래 · 노선도 계산
tests/      pytest
data/       main 에 커밋하는 구역 자료 (실거래는 data 브랜치)
research/   수집한 단서 · 팩트체크 기록
web/        Next.js 사이트 (scripts/prepare.ts 가 public/data/site.json 을 만든다)
scripts/    verify.sh · weekly_update.sh · publish_data.sh
docs/       SPEC · PLAN · DESIGN · TASKS
```
