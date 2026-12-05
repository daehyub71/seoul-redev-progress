# PLAN — seoul-redev-progress

> v0.5 · 2026-12-05 (v0.4 → v0.5: 소규모 정비 레이어 M8 — SPEC v0.6 F32 · D29) · 이전 v0.4 (v0.3 → v0.4: 노선도판 F31 — `pipeline/metro.py` · T6-12 · T6-13) · 이전 v0.3 · 2026-12-05 · SPEC v0.4 기준 (v0.2 → v0.3: 실거래 2006년~(국토부 API) · 지번 · 구역별 파일, 보조 레이어(기존 지하철 · 학교) 모듈, M4 범위 넓힘 · M6에 비교 · 첫 화면 목록 · 바탕 전환 — v0.1 → v0.2: 고시 직접 수집 · 새 구역 · 실거래가 추가, 마일스톤 M4 실거래가 신설로 DESIGN · 웹 · 배포가 M5 · M6 · M7로 밀림)

## 1. 구조

```
~/.cache/seoul-redev-progress/raw/     원본 (엑셀 · SHP 묶음) — 저장소 밖
        │ pipeline.fetch
        ▼
pipeline.xlsx ─▶ pipeline.zones ─┐
pipeline.shp ─▶ pipeline.proj ─▶ pipeline.boundary ─┤─▶ pipeline.match ─▶ data/zones.json
                                 data/aliases.json ─┘                    data/zones.geojson
research/news-*.md · youtube-*.json ─▶ pipeline.items (기계 검사) ─▶ data/items.json
research/verify-*.json ─▶ pipeline.verify (판정 반영) ─────────────▶ zones.update · items.verdict
서울시 시보 · 구 고시 API ─▶ pipeline.gosi ─▶ research/gosi-*.json (단서) ─▶ claims
data/new_zones.json (손으로, F24) ─▶ pipeline.build ─▶ zones (new_zone 표식)
서울 실거래 API(2024~) ─┐
국토부 실거래 API(2006~2023, 아파트 · 연립다세대 · 단독다가구) ─┤─▶ ~/.cache/…/trades/ ─▶ pipeline.trades
                                                              │   (합치기 · 경계 안 · 해제 표시 · 요약)
                                                              └─▶ data/trades_index.json + data/trades/{zone_id}.json
OSM Overpass ─▶ pipeline.subway ─▶ data/subway.geojson        (기존 지하철, 달 1회)
학교위치표준데이터 ─▶ pipeline.schools ─▶ data/schools.json    (서울 초 · 중 · 고, 달 1회)
        │
        ▼  web/scripts/prepare.ts (빌드 때)
철도 /data/* · 공매 items.json ─▶ web/public/data/site.json ─▶ Next.js 정적 export ─▶ Cloudflare Workers
```

![시스템 구조](images/plan-architecture.png)

*그림 1. 세 갈래 — 공식 자료(엑셀 · 경계 → 구역 자료), 단서와 팩트체크(주 1회 수집 → 소식 · 영상 자료, 확인된 것만 구역 단계를 바꿈), 웹(빌드 때 구역 · 철도 · 공매 자료를 묶어 정적 사이트로). 서버 · DB 없음.*

저장소 하나. 파이프라인은 루트(`pipeline/` · `tests/`), 웹은 `web/`.

## 2. 모듈

| 모듈 | 맡는 일 | 요구사항 |
|---|---|---|
| `pipeline/fetch.py` | 열린데이터광장 파일 목록 읽기 · 최신 판 내려받기 · 판 기록 | F1 |
| `pipeline/xlsx.py` | 표준 라이브러리 XLSX 읽기(sharedStrings · 병합 머리글 · 날짜 일련번호) | F2 |
| `pipeline/zones.py` | 엑셀 행 → 구역, 단계 · 유형 정규화, 지번 파싱 | F2 |
| `pipeline/shp.py` | SHP 다각형 · DBF 읽기(파일 단위 글자 판정) · 코드정의표 | F3 |
| `pipeline/proj.py` | EPSG:5174 → WGS84 (TM 역변환 + 7매개변수) | F3 |
| `pipeline/boundary.py` | 범위 유형 고르기 · 단순화 · 중심 · 점-다각형 · 겹침 넓이 | F3 · F5 |
| `pipeline/match.py` | 이름 정규화 · 구역 ↔ 경계 맞춤 · 별칭 표 · 지번 좌표 대체 · 못 맞춘 목록 | F4 · F5 |
| `pipeline/items.py` | 수집 원문 → 소식 · 영상 후보, 허용 도메인 · 구역 맞춤 검사 | F6~F8 |
| `pipeline/verify.py` | 팩트체크 기록 검사 · 판정 반영 · 공식 판에 흡수 | F9 · F10 |
| `pipeline/collect.py` | Codex 지시문 만들기 · ego lite 검색 호출 · 주장 목록 만들기 | F6 · F7 · F20 |
| `pipeline/gosi.py` | 서울시 시보 · 구 고시 API → 정비 관련 고시 단서, 구역 맞춤 후보 (v0.2) | F23 |
| `pipeline/trades.py` | 서울시 실거래 API 받기(연 · 구 단위 캐시) · 행 정규화 · 지번 → 좌표 → 경계 안 · 구역 요약 · 구역별 파일 쓰기 (v0.2, v0.3 고침) | F25 · N9 · N10 |
| `pipeline/molit.py` | 국토부 실거래 API 3종 받기(구 × 계약 연월, 쪽 나눔, 하루 한도 안에서 이어받기) · XML → 서울시 행과 같은 꼴로 정규화 (v0.3) | F25 · N9 |
| `pipeline/subway.py` | OSM Overpass로 운영 중 지하철 노선 · 역 받기 · 단순화 (v0.3) | F27 |
| `pipeline/schools.py` | 학교위치표준데이터에서 서울 운영 초 · 중 · 고 추리기 (v0.3) | F28 |
| `pipeline/metro.py` | 지하철 선형에서 역 순서(이웃 역) · 격자 자리 계산 → `data/metro.json` (v0.4) | F31 |
| `pipeline/build.py` | 전체를 묶어 `data/*.json` 쓰기 · 새 구역(`data/new_zones.json`) 합치기 · 소규모 정비 `data/small_zones.{json,geojson}` 쓰기(v0.5) · 데이터 검사 | N5 · F22 · F24 · F32 |
| `web/` | prepare(받기 · 겹침 계산) · 지도(레이어 7종 · 바탕 전환) · 필터 · 상세(실거래 · 진행현황) · 비교 · 첫 화면 목록 | F11~F19 · F25~F30 |

주소 색인은 `sudogwon-onbid/feed/addr_index.py`를 경로로 읽어 쓴다(복사하지 않음). 색인이 없으면 지번 좌표 대체만 건너뛴다.

## 3. 마일스톤

| | 범위 | 완료 기준 |
|---|---|---|
| M0 | 실측 | ✅ `docs/MEASURE.md` |
| M1 | 수집 · 구역 표 (fetch · xlsx · zones) | AC1 · 검증 스크립트 통과 |
| M2 | 경계 · 맞춤 (shp · proj · boundary · match) | AC2 · 못 맞춘 목록 · F5 기준 실측 |
| M3 | 소식 · 영상 · 팩트체크 (items · verify · collect) + 고시 직접 수집 (gosi) + 새 구역 | AC3 · AC4 · AC7 · 12-04 시험 수집분이 흐름대로 반영 |
| M4 | 실거래 (trades · molit — 2006년~ · 지번 · 연식별 평당가 · 구역별 파일) + 보조 레이어 자료 (subway · schools) (v0.2 신설, v0.3 넓힘) | AC8 · AC9의 자료 쪽 |
| M5 | DESIGN — Claude Design 캔버스 시안 (지도 레이어 · 실거래 탭 · 진행현황 · 비교 · 첫 화면 목록 · 모바일) | 사용자 합의 · DESIGN.md |
| M6 | 웹 | AC5 · AC9 · AC10 · 화면 점검 |
| M7 | 주간 실행 · 배포 · 공개 | AC6 · 보안 점검 · README 2종 |
| M8 | 소규모 정비 레이어 (v0.5, SPEC v0.6 F32) — boundary 소규모 단계표 · build 별도 파일 · trades 가 두 경계를 함께 읽음 · 웹 레이어 · 상세 | AC11 · verify.sh all · 화면 점검 |

M1~M4는 화면이 없어 M5 합의 전에 진행한다. M5 시안은 실제 경계 · 실거래 요약 자료로 만든다.

## 4. 테스트 전략

- 로직 모듈은 테스트 먼저(TDD). 픽스처는 손으로 만든 작은 XLSX · SHP · DBF 바이트(원본 자료를 저장소에 넣지 않는다)와 원본에서 뽑은 몇 줄짜리 표본.
- 좌표 변환: 알려진 기준점 몇 개 + "지번 좌표가 그 구역 다각형 안" 교차 검사(원본이 캐시에 있을 때만 도는 통합 테스트).
- 수집 도구(Codex · ego lite)는 호출부를 얇게 두고 테스트에서는 고정 응답으로 바꾼다.
- 데이터 검사(`pipeline.build --check`): 구역 수 급변(±10%) · 서울 밖 좌표 · 판정 없는 항목 · 1차 출처 없는 "확인됨" · 허용 도메인 밖 링크 · 같은 입력 두 번 돌려 바이트 동일.
- 웹: 순수 로직(필터 · 겹침 계산 · 주소창 쿼리) Vitest, 핵심 컴포넌트 렌더 테스트, 빌드.
- `scripts/verify.sh [py|web|all]` — 단계별 한 줄 요약. 에이전트도 주 세션도 이것으로 먼저 확인한다.

## 5. 에이전트 운영

- 마일스톤마다: 주 세션이 계약(타입 · 시그니처 · 파일 범위)을 정함 → Haiku 구현(모듈 묶음별, 테스트 먼저) → `verify.sh` → 실패 출력만 들고 Haiku 수정 1회 → Opus 검증 한 번(검증 출력 · 변경분 · 표본 대조 · 보안).
- 팩트체크: 주 세션이 1차 출처를 열어 판정, Opus가 표본을 독립 대조.
- 실행 기록은 TASKS 끝의 "에이전트 작업 기록" 표에.

## 6. 주간 운영 (F20 · F21)

금요일 10:00 `scripts/weekly_update.sh`:
1. 작업 트리에 커밋 안 된 변경이 있으면 건너뛴다
2. 공식 자료 판 확인 · 바뀌었으면 내려받아 다시 만들기
3. Codex 웹 검색 → `research/news-YYYY-MM-DD.md` (읽기 전용 · 빈 임시 폴더)
3-1. 서울시 시보(지난주 분) · 구 고시 API → `research/gosi-YYYY-MM-DD.json` (v0.2)
3-2. 실거래 — 서울시 API 올해(6일 지나면) · 작년(31일 지나면)만 다시 받고 그 앞(국토부 포함)은 캐시 → `data/trades_index.json` · `data/trades/` (v0.2, v0.3 고침)
3-3. 매월 첫 주에만: 기존 지하철(OSM) · 학교 위치 판 확인 (v0.3)
4. 그 소식에 나온 구역 + 확인된 변경이 있는 구역을 ego lite로 유튜브 검색 → `research/youtube-YYYY-MM-DD.json`
5. 기계 검사 → `data/items.json`("확인 중") · `research/claims-YYYY-MM-DD.md`(팩트체크할 주장 목록)
6. `verify.sh py` 통과 시 커밋 · 푸시(자동 배포), 실패하면 되돌리고 맥 알림
7. 맥 알림: "팩트체크할 주장 N건"

![주간 흐름](images/plan-weekly.png)

*그림 2. 한 주의 흐름. 서울시 고시가 많이 나오는 목요일 다음 날인 금요일 10:00에 자동 수집이 돌아 "확인 중"으로 게시하고 주장 목록을 만든다. 그 뒤 세션에서 1차 출처를 열어 판정을 쓰고 단계 변화를 게시한다. 구역 단계는 확인된 뒤에만 바뀐다.*

세션에서: 주장 목록을 1차 출처와 대조 → `research/verify-YYYY-MM-DD.json` → `pipeline.verify` → 커밋 · 푸시.

## 7. 리스크

| 리스크 | 대응 |
|---|---|
| 엑셀 머리글 · 파일 이름이 분기마다 바뀜 | 머리글 문자열로 열 찾기, 못 찾으면 멈추고 알림. 이전 판 자료는 그대로 둔다 |
| 경계와 엑셀의 기준일이 다름(9월 판 vs 6월 말) | 단계는 엑셀 우선, 경계의 단계 코드가 더 뒤 단계면 목록으로 내고 화면에 둘 다 표시 |
| 이름이 비슷한 구역 혼동 | 지번 · 동 · 경계로 가르기, 맞춤 불확실은 싣지 않음 |
| 자치구 사이트 EUC-KR · 스크립트 링크 | `curl` + 글자 변환, 그래도 안 되면 ego lite |
| Codex · ego lite 실패 | 그 단계만 건너뛰고 나머지는 진행, 알림 |
| 유튜브 로그인 · 사람 확인 화면 | 우회하지 않고 멈춘다(철도 프로젝트와 같음) |
| 팩트체크가 밀림 | "확인 중"으로 남을 뿐 단계는 틀리지 않는다. 4주 넘게 "확인 중"인 주장은 목록 맨 위로 |
| 철도 · 공매 자료 형식 변경 | prepare가 필드를 검사하고 그 레이어만 뺀다 |
| 시보 페이지 형식이 바뀜 · 주차 글이 늦게 올라옴 | 고시 줄을 못 뽑으면 그 주는 건너뛰고 알림. 날짜는 고시문 원문(토지이음 · 구 게시판)으로 대조 |
| 실거래 API 한도 · 키 만료 | 월 · 구 단위 캐시, 한도 초과 시 이전 요약 유지(N9). 키는 `.env.local`, 출력에서 가림 |
| 실거래 지번이 좌표로 안 바뀜(신규 필지 · 산) | 좌표화 실패 건수를 보고서에 내고 그 거래는 세지 않는다. 표본 대조(AC8) |
| 옛 지번이 지금 지번과 다름(2006~ 사이 합필 · 분필 · 재개발 완료) | 지금 주소 색인으로 못 찾는 옛 지번은 실패로 세고, 해마다 실패율을 보고서에 낸다. 실패율이 높은 해는 화면에 「옛 거래 일부 누락」 (v0.3) |
| 국토부 단독/다가구 지번 공개 범위 | 실측(12-05): 가려져 있음(「9*」) → 법정동 참고값으로(D26) |
| 연립다세대 응답에 법정동 코드 없음(동 이름만) | (구 코드, 동 이름) → 법정동 코드 표를 서울시 응답 · 아파트 응답에서 만든다. 못 바꾼 이름은 보고서에 (v0.3) |
| 국토부 첫 수집 호출 수(구 25 × 216개월 × 3종 ≈ 16,200) | API별 하루 한도 안에서 이어받기(캐시가 진행 기록), 1~2일에 나눠 돈다 (v0.3) |
| 구역별 파일 크기 · 저장소 크기 | 실측(12-05): 2006년~ 합계 51MB · 구역 565 → `data` 브랜치 덮어쓰기(D27, `scripts/publish_data.sh`). 파일 하나 300KB 넘으면 목록을 10 → 7 → 5 → 3년으로 줄이고 월별 통계는 전 기간 (v0.3) |
