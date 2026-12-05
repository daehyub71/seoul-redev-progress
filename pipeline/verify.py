"""팩트체크 기록(research/verify-*.json)을 읽어 구역 단계 갱신 · 준공 제외 · 보고서를 만드는 모듈.

기록은 주 세션이 1차 출처를 직접 열어 대조한 결과다. 수집한 쪽(ChatGPT · 유튜브 등)은 스스로
확인했다고 기록할 수 없고, 「확인됨」은 정부 · 지자체(go.kr) 1차 출처 링크가 있어야 한다(AC4).
단계는 confirmed 기록만 바꾸며, 구역의 공식 단계는 그대로 두고 update 키에 갱신을 싣는다.
"""

from __future__ import annotations

import datetime
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlsplit

from pipeline.zones import STAGES

PRIMARY_HOST_SUFFIXES: Final[tuple[str, ...]] = ("go.kr",)
COLLECTORS: Final[frozenset[str]] = frozenset({"codex", "chatgpt", "youtube", "ego", "gemini"})
VERDICTS: Final[tuple[str, ...]] = ("confirmed", "pending", "conflict")
COMPLETED: Final[str] = "completed"
_DATE_RE: Final[re.Pattern[str]] = re.compile(r"\d{4}-\d{2}-\d{2}")


class VerifyError(ValueError):
    """검증 기록이 규칙에 맞지 않을 때 던지는 오류(파일 · 기록 id 를 담는다)."""


@dataclass(frozen=True)
class Record:
    """팩트체크 기록 한 건.

    Attributes:
        id: 기록 id(전역에서 유일).
        zone_id: 구역 id.
        claim: 주장 요약.
        stage: 주장된 단계(없으면 None, "completed" 는 준공).
        date: 단계 날짜 ISO(없으면 None).
        households: 세대수(없으면 None).
        floors: 층수(없으면 None).
        lead_urls: 소식 · 영상 주소들.
        primary_url: 1차 출처 주소(없으면 None).
        verdict: confirmed | pending | conflict.
        note: 메모.
        checked_on: 확인 날짜 ISO.
        checker: 확인한 쪽.
    """

    id: str
    zone_id: str
    claim: str
    stage: str | None
    date: str | None
    households: int | None
    floors: int | None
    lead_urls: tuple[str, ...]
    primary_url: str | None
    verdict: str
    note: str
    checked_on: str
    checker: str


def is_primary_url(url: str | None) -> bool:
    """주소의 호스트가 1차 출처 도메인(go.kr) 안인지 본다.

    Args:
        url: 주소. None 이면 False.

    Returns:
        http(s) 이고 호스트가 PRIMARY_HOST_SUFFIXES 중 하나와 같거나 그 하위이면 True.
    """
    if not isinstance(url, str):
        return False
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return False
    host = (parts.hostname or "").lower()
    return any(host == s or host.endswith("." + s) for s in PRIMARY_HOST_SUFFIXES)


def _is_iso_date(value: object) -> bool:
    """YYYY-MM-DD 형식의 실제 날짜인지 본다."""
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _is_http_url(value: object) -> bool:
    """http(s) 주소 문자열인지 본다."""
    if not isinstance(value, str):
        return False
    return urlsplit(value).scheme in ("http", "https") and bool(urlsplit(value).netloc)


def _check_record(
    raw: object, path_name: str, zone_ids: set[str], known_stages: set[str], removed_ids: frozenset[str]
) -> Record:
    """기록 한 건을 검사하고 Record 로 바꾼다.

    Raises:
        VerifyError: 규칙을 어겼을 때(파일 이름 · 기록 id 를 담는다).
    """
    if not isinstance(raw, dict):
        raise VerifyError(f"{path_name}: 기록이 객체가 아니다")
    rid = raw.get("id")
    where = f"{path_name} · {rid}"
    if not isinstance(rid, str) or not rid:
        raise VerifyError(f"{path_name}: 기록 id 가 없다")
    zone_id = raw.get("zone_id")
    verdict = raw.get("verdict")
    stage = raw.get("stage")
    # 준공으로 목록에서 뺀 구역(D13)의 completed 기록만 removed_ids 로 허용한다. 그 밖의 없는 id 는 거부한다.
    if zone_id not in zone_ids and not (stage == COMPLETED and zone_id in removed_ids):
        raise VerifyError(f"{where}: zone_id 가 구역 목록에 없다: {zone_id}")
    if verdict not in VERDICTS:
        raise VerifyError(f"{where}: verdict 값이 틀렸다: {verdict}")
    if stage is not None and stage != COMPLETED and stage not in known_stages:
        raise VerifyError(f"{where}: 알 수 없는 stage: {stage}")
    date = raw.get("date")
    if date is not None and not _is_iso_date(date):
        raise VerifyError(f"{where}: date 가 ISO 날짜가 아니다: {date}")
    checked_on = raw.get("checked_on")
    if not _is_iso_date(checked_on):
        raise VerifyError(f"{where}: checked_on 이 ISO 날짜가 아니다: {checked_on}")
    checker = raw.get("checker")
    if not isinstance(checker, str) or not checker:
        raise VerifyError(f"{where}: checker 가 없다")
    if checker in COLLECTORS:
        raise VerifyError(f"{where}: 수집한 쪽({checker})은 스스로 확인할 수 없다")
    lead_raw = raw.get("lead_urls", [])
    if not isinstance(lead_raw, list) or not all(_is_http_url(u) for u in lead_raw):
        raise VerifyError(f"{where}: lead_urls 는 http(s) 주소 목록이어야 한다")
    primary = raw.get("primary_url")
    if primary is not None and not isinstance(primary, str):
        raise VerifyError(f"{where}: primary_url 형식 오류")
    if verdict == "confirmed" and not is_primary_url(primary):
        raise VerifyError(f"{where}: confirmed 는 1차 출처(go.kr) 주소가 있어야 한다")
    households = raw.get("households")
    floors = raw.get("floors")
    for label, value in (("households", households), ("floors", floors)):
        if value is not None and (not isinstance(value, int) or isinstance(value, bool)):
            raise VerifyError(f"{where}: {label} 는 정수 또는 null 이어야 한다")
    claim = raw.get("claim")
    note = raw.get("note", "")
    return Record(
        id=rid,
        zone_id=str(zone_id),
        claim=str(claim) if claim is not None else "",
        stage=stage,
        date=date,
        households=households,
        floors=floors,
        lead_urls=tuple(lead_raw),
        primary_url=primary,
        verdict=str(verdict),
        note=str(note) if note is not None else "",
        checked_on=str(checked_on),
        checker=checker,
    )


def load_records(
    research_dir: Path,
    zone_ids: set[str],
    known_stages: set[str],
    removed_ids: frozenset[str] = frozenset(),
) -> list[Record]:
    """research_dir 의 verify-*.json 을 이름순으로 모두 읽고 검사한다.

    Args:
        research_dir: 연구 폴더.
        zone_ids: 구역 id 집합(zone_id 검사). 빌드는 준공 제외 전 목록을 넘긴다.
        known_stages: 알려진 단계 값(null · "completed" 는 따로 허용).
        removed_ids: 이미 준공으로 목록에서 뺀 구역 id(D13). 여기 든 구역의 completed 기록만 허용한다.

    Returns:
        검사를 통과한 기록 목록(파일 이름순, 파일 안 순서 유지).

    Raises:
        VerifyError: 규칙을 어긴 기록이 있을 때.
    """
    records: list[Record] = []
    seen: set[str] = set()
    for path in sorted(research_dir.glob("verify-*.json")):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise VerifyError(f"{path.name}: JSON 을 읽을 수 없다") from exc
        if not isinstance(doc, dict) or not isinstance(doc.get("records"), list):
            raise VerifyError(f"{path.name}: records 목록이 없다")
        for raw in doc["records"]:
            record = _check_record(raw, path.name, zone_ids, known_stages, removed_ids)
            if record.id in seen:
                raise VerifyError(f"{path.name}: 기록 id 중복: {record.id}")
            seen.add(record.id)
            records.append(record)
    return records


def _stage_index(stage: str | None) -> int:
    """STAGES 안의 순서. 없으면 -1."""
    return STAGES.index(stage) if stage in STAGES else -1


def _candidate_key(record: Record) -> tuple[str, int]:
    """후보 비교 키: 날짜 늦은 것, 같으면 단계 순서가 뒤인 것."""
    return (record.date or "", _stage_index(record.stage))


def apply_updates(
    zones: list[dict[str, Any]], records: Sequence[Record], official_as_of: str
) -> dict[str, Any]:
    """확인된(confirmed) 기록을 구역에 반영한다. zones 는 제자리에서 바뀐다.

    구역마다 update 키(기본 None)를 두고, 단계 갱신 후보가 있으면 그 값을 싣는다.
    stage 가 "completed" 인 확인 기록은 그 구역을 zones 에서 뺀다(D13 준공 제외).

    Args:
        zones: zones.json 의 구역 문서 목록.
        records: load_records 결과.
        official_as_of: 공식 자료 기준일(ISO). 기준일 뒤의 날짜만 단계 갱신 후보가 된다(STAGES 밖 단계).

    Returns:
        {"updates", "absorbed", "completed_confirmed", "verdict_counts"} 보고서 조각.
    """
    by_id = {z["id"]: z for z in zones}
    for z in zones:
        z["update"] = None

    verdict_counts: dict[str, int] = {v: 0 for v in VERDICTS}
    for r in records:
        verdict_counts[r.verdict] += 1

    confirmed = [r for r in records if r.verdict == "confirmed" and r.zone_id in by_id]

    # 준공: 확인된 completed 기록이 있는 구역은 zones 에서 뺀다(가장 늦은 날짜 기록 하나).
    completed: dict[str, Record] = {}
    for r in records:
        if r.verdict != "confirmed" or r.stage != COMPLETED:
            continue
        prev = completed.get(r.zone_id)
        if prev is None or (r.date or "") > (prev.date or ""):
            completed[r.zone_id] = r
    completed_rows = [
        {
            "zone_id": zid,
            "name": by_id[zid].get("name") if zid in by_id else None,
            "date": rec.date,
            "record_id": rec.id,
        }
        for zid, rec in sorted(completed.items())
    ]

    updates: list[dict[str, Any]] = []
    absorbed: list[dict[str, str]] = []
    candidates: dict[str, list[Record]] = {}
    for r in confirmed:
        if r.stage is None or r.stage == COMPLETED or r.zone_id in completed:
            continue
        zone = by_id[r.zone_id]
        zone_stage = zone["stage"]
        if zone_stage in STAGES and r.stage in STAGES:
            is_candidate = STAGES.index(r.stage) > STAGES.index(zone_stage)
        else:
            is_candidate = r.date is not None and r.date > official_as_of
        if is_candidate:
            candidates.setdefault(r.zone_id, []).append(r)
        else:
            absorbed.append(
                {"zone_id": r.zone_id, "record_id": r.id, "stage": r.stage, "official_stage": zone_stage}
            )

    for zid, recs in candidates.items():
        best = max(recs, key=_candidate_key)
        zone = by_id[zid]
        zone["update"] = {
            "stage": best.stage,
            "date": best.date,
            "source_url": best.primary_url,
            "checked_on": best.checked_on,
            "record_id": best.id,
        }
        updates.append(
            {
                "zone_id": zid,
                "name": zone.get("name"),
                "from": zone["stage"],
                "to": best.stage,
                "date": best.date,
                "record_id": best.id,
            }
        )

    zones[:] = [z for z in zones if z["id"] not in completed]
    return {
        "updates": sorted(updates, key=lambda u: u["zone_id"]),
        "absorbed": sorted(absorbed, key=lambda a: (a["zone_id"], a["record_id"])),
        "completed_confirmed": completed_rows,
        "verdict_counts": dict(sorted(verdict_counts.items())),
    }


__all__ = [
    "COLLECTORS",
    "PRIMARY_HOST_SUFFIXES",
    "Record",
    "VerifyError",
    "apply_updates",
    "is_primary_url",
    "load_records",
]
