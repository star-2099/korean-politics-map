#!/usr/bin/env python3
"""Fetch National Assembly member APIs and compare them with the published baseline.

Safety: this script NEVER edits data/politicians.json, commits, pushes, or deploys.
Only an allow-list of non-contact fields is included in the downloadable report.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
BASELINE_PATH = ROOT / "data" / "politicians.json"
OUTPUT_DIR = ROOT / "refresh-output"
BASE_URL = "https://open.assembly.go.kr/portal/openapi/{}"
PAGE_SIZE = 100
MAX_PAGES = 100
TIMEOUT_SECONDS = 45

# These IDs are recorded in the project's published source_apis metadata.
SERVICE_IDS = {
    "members": "nwvrqwxyaytdsfvhu",
    "historical_terms": "nfzegpkvaclgtscxt",
    "homepage_lookup": "ALLNAMEMBER",
}

# Keep only fields needed for public political-information comparison.
# Do NOT add birth dates, phone numbers, emails, homepages, aide names,
# secretary names, or other personal/contact fields to these allow-lists.
SAFE_FIELDS = {
    "members": {
    "MONA_CD", "HG_NM", "POLY_NM", "ORIG_NM", "ELECT_GBN_NM",
    "UNITS", "REELE_GBN_NM", "CMIT_NM", "CMITS", "JOB_RES_NM",
    "NAAS_HP_URL",
    },
    "historical_terms": {
        "MONA_CD", "HG_NM", "HJ_NM", "FRTO_DATE", "ORIG_NM",
        "POLY_NM", "UNITS", "PROFILE_SJ", "PROFILE_UNIT_CD",
        "PROFILE_UNIT_NM",
    },
    "homepage_lookup": {
        "NAAS_CD", "NAAS_NM", "PLPT_NM", "ELECD_NM", "NAAS_HP_URL",
    },
}

CURRENT_COMPARE = {
    "HG_NM": "name",
    "POLY_NM": "party",
    "ORIG_NM": "electoral_district",
    "ELECT_GBN_NM": "election_type",
    "UNITS": "term_history_raw",
    "REELE_GBN_NM": "reelection_status",
    "CMIT_NM": "committee",
    "CMITS": "committees",
    # JOB_RES_NM is a committee role (위원/간사/위원장), not the office title.
}

HISTORY_COMPARE = {
    "HG_NM": "name",
    "HJ_NM": "hanja_name",
    "FRTO_DATE": "activity_period_original",
    "PROFILE_SJ": "history_description",
    "PROFILE_UNIT_CD": "profile_unit_code",
    "PROFILE_UNIT_NM": "term",
}


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].upper()


def text_of(parent: ET.Element, wanted: str) -> str | None:
    wanted = wanted.upper()
    for child in parent.iter():
        if local_name(child.tag) == wanted:
            value = (child.text or "").strip()
            if value:
                return value
    return None


def parse_xml_page(xml_bytes: bytes, service_id: str) -> tuple[list[dict[str, str]], int | None]:
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise RuntimeError("국회 API 응답을 XML로 해석하지 못했습니다.") from exc

    result_code = text_of(root, "CODE")
    if result_code and result_code != "INFO-000":
        result_message = text_of(root, "MESSAGE") or "메시지 없음"
        raise RuntimeError(f"국회 API 오류({result_code}): {result_message}")

    total_text = text_of(root, "list_total_count")
    try:
        total = int(total_text) if total_text is not None else None
    except ValueError:
        total = None

    rows: list[dict[str, str]] = []
    for element in root.iter():
        if local_name(element.tag) != "ROW":
            continue
        record: dict[str, str] = {}
        for child in list(element):
            key = local_name(child.tag)
            value = (child.text or "").strip()
            if value:
                record[key] = value
        if record:
            rows.append(record)

    return rows, total


def request_page(
    service_id: str,
    api_key: str,
    page: int,
    extra_params: dict[str, str] | None = None,
) -> tuple[list[dict[str, str]], int | None]:
    params = {
        "KEY": api_key,
        "Type": "xml",
        "pIndex": str(page),
        "pSize": str(PAGE_SIZE),
    }
    if extra_params:
        reserved = {"KEY", "Type", "pIndex", "pSize"}
        collisions = reserved.intersection(extra_params)
        if collisions:
            raise RuntimeError("API 추가 요청인자에 예약된 공통 매개변수가 포함되어 있습니다.")
        params.update({str(k): str(v) for k, v in extra_params.items()})
    query = urllib.parse.urlencode(params)
    url = BASE_URL.format(service_id) + "?" + query
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "korean-politics-map-refresh-check/1.0",
            "Accept": "application/xml,text/xml,*/*",
        },
        method="GET",
    )

    last_code: int | None = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                if response.status != 200:
                    raise RuntimeError(f"국회 API HTTP 상태 코드: {response.status}")
                body = response.read()
            return parse_xml_page(body, service_id)
        except urllib.error.HTTPError as exc:
            last_code = exc.code
            if attempt == 2:
                raise RuntimeError(f"국회 API HTTP 오류: {last_code}") from None
                except urllib.error.URLError as exc:
            if attempt == 2:
                reason = getattr(exc, "reason", exc)
                raise RuntimeError(
                    f"국회 API 연결 실패: {type(reason).__name__}: {reason}"
                ) from None
        if attempt < 2:
            time.sleep(2 ** attempt)

    raise RuntimeError(f"국회 API 요청 실패: HTTP {last_code or 'unknown'}")


def fetch_all(service_id: str, api_key: str, kind: str) -> tuple[list[dict[str, str]], int | None]:
    all_rows: list[dict[str, str]] = []
    reported_total: int | None = None

    for page in range(1, MAX_PAGES + 1):
        rows, page_total = request_page(service_id, api_key, page)
        if page_total is not None:
            if reported_total is None:
                reported_total = page_total
            elif reported_total != page_total:
                raise RuntimeError(f"{kind}: 페이지 사이 전체 건수가 달라졌습니다. 다음 실행에서 다시 확인하세요.")
        all_rows.extend(rows)

        if reported_total is not None and len(all_rows) >= reported_total:
            break
        if not rows or len(rows) < PAGE_SIZE:
            break
        time.sleep(0.25)
    else:
        raise RuntimeError(f"{kind}: 최대 페이지 수({MAX_PAGES})를 초과했습니다.")

    if not all_rows:
        raise RuntimeError(f"{kind}: API에서 데이터가 0건 반환되었습니다. 기존 공개자료는 건드리지 않았습니다.")

    allowed = SAFE_FIELDS[kind]
    safe_rows: list[dict[str, str]] = []
    for row in all_rows:
        safe = {key: value for key, value in row.items() if key in allowed}
        if safe:
            safe_rows.append(safe)

    if reported_total is not None and len(safe_rows) != reported_total:
        raise RuntimeError(
            f"{kind}: 전체 건수({reported_total})와 안전 필터 적용 행 수({len(safe_rows)})가 일치하지 않습니다."
        )

    return safe_rows, reported_total


def fetch_historical_terms_for_baseline(
    service_id: str,
    api_key: str,
    baseline_records: list[dict[str, Any]],
) -> tuple[list[dict[str, str]], int]:
    """Re-query the history endpoint one profile at a time.

    The historical-profile endpoint requires HG_NM, PROFILE_SJ, MONA_CD,
    and PROFILE_UNIT_CD in addition to the common KEY/Type/paging arguments.
    Those exact query values are retained in each published record's
    source_fields, so no values are guessed or synthesized here.
    """
    if not baseline_records:
        raise RuntimeError(
            "historical_terms: 기준 파일에 조회할 기존 이력 레코드가 없습니다. "
            "목록형 API와 상세형 API를 구분해 설정해야 합니다."
        )

    required_fields = ("HG_NM", "PROFILE_SJ", "MONA_CD", "PROFILE_UNIT_CD")
    safe_rows: list[dict[str, str]] = []
    seen_profiles: set[tuple[str, str, str]] = set()

    for index, baseline_record in enumerate(baseline_records, start=1):
        source_fields = baseline_record.get("source_fields")
        if not isinstance(source_fields, dict):
            source_fields = {}

        # Prefer exact source request values; use normalized display fields only
        # where the published record retained an equivalent exact value.
        params = {
            "HG_NM": tidy(source_fields.get("HG_NM") or baseline_record.get("name")),
            "PROFILE_SJ": tidy(source_fields.get("PROFILE_SJ") or baseline_record.get("history_description")),
            "MONA_CD": tidy(source_fields.get("MONA_CD") or baseline_record.get("politician_id")),
            "PROFILE_UNIT_CD": tidy(source_fields.get("PROFILE_UNIT_CD") or baseline_record.get("profile_unit_code")),
        }
        missing = [field for field, value in params.items() if not value]
        if missing:
            record_name = tidy(baseline_record.get("name")) or f"이력 {index}"
            raise RuntimeError(
                f"historical_terms: {record_name} 조회에 필요한 요청값이 없습니다: "
                + ", ".join(missing)
            )

        profile_key = (params["MONA_CD"], params["PROFILE_UNIT_CD"], params["PROFILE_SJ"])
        if profile_key in seen_profiles:
            raise RuntimeError(
                "historical_terms: 기준 파일에 동일한 의원·대수·프로필 조합이 중복되어 있습니다."
            )
        seen_profiles.add(profile_key)

        rows, _reported_total = request_page(
            service_id,
            api_key,
            page=1,
            extra_params={key: str(value) for key, value in params.items() if value is not None},
        )

        exact_matches = [
            row for row in rows
            if str(row.get("MONA_CD", "")).strip() == params["MONA_CD"]
            and str(row.get("PROFILE_UNIT_CD", "")).strip() == params["PROFILE_UNIT_CD"]
            and str(row.get("PROFILE_SJ", "")).strip() == params["PROFILE_SJ"]
        ]
        if len(exact_matches) != 1:
            record_name = tidy(baseline_record.get("name")) or f"이력 {index}"
            raise RuntimeError(
                f"historical_terms: {record_name}의 정확히 일치하는 API 이력을 1건 확인하지 못했습니다 "
                f"(일치 {len(exact_matches)}건, 응답 행 {len(rows)}건)."
            )

        row = exact_matches[0]
        allowed = SAFE_FIELDS["historical_terms"]
        safe = {key: value for key, value in row.items() if key in allowed}
        if not safe:
            raise RuntimeError("historical_terms: 안전 필터 후 남은 필드가 없습니다.")
        safe_rows.append(safe)
        if index < len(baseline_records):
            time.sleep(0.2)

    return safe_rows, len(safe_rows)


def get_code(row: dict[str, Any]) -> str:
    return str(row.get("MONA_CD") or row.get("NAAS_CD") or row.get("mona_cd") or row.get("naas_cd") or "").strip()


def baseline_index(records: list[dict[str, Any]], kind: str) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for record in records:
        code = str(record.get("politician_id") or "").strip()
        if not code:
            continue
        result[code] = record
    return result


def tidy(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, list):
        value = ", ".join(str(x) for x in value)
    value = str(value).strip()
    return value or None


def compare_kind(
    kind: str,
    api_rows: list[dict[str, str]],
    baseline_records: list[dict[str, Any]],
) -> dict[str, Any]:
    baseline = baseline_index(baseline_records, kind)
    api_by_id: dict[str, dict[str, str]] = {}
    duplicate_codes: list[str] = []
    missing_codes = 0

    for row in api_rows:
        code = get_code(row)
        if not code:
            missing_codes += 1
            continue
        if code in api_by_id:
            duplicate_codes.append(code)
        api_by_id[code] = row

    if missing_codes:
        raise RuntimeError(f"{kind}: 의원 코드가 없는 API 행이 {missing_codes}건 있어 비교를 중단했습니다.")
    if duplicate_codes:
        sample = ", ".join(sorted(set(duplicate_codes))[:5])
        raise RuntimeError(f"{kind}: API에서 중복 의원 코드가 발견되었습니다: {sample}")

    added = sorted(set(api_by_id) - set(baseline))
    removed = sorted(set(baseline) - set(api_by_id))
    mapping = CURRENT_COMPARE if kind == "members" else HISTORY_COMPARE
    changed: list[dict[str, Any]] = []

    for code in sorted(set(api_by_id) & set(baseline)):
        api_row = api_by_id[code]
        old_record = baseline[code]
        field_changes: list[dict[str, str]] = []
        for api_field, baseline_field in mapping.items():
            new_value = tidy(api_row.get(api_field))
            old_value = tidy(old_record.get(baseline_field))
            if new_value is None or old_value is None:
                continue
            if new_value != old_value:
                field_changes.append({
                    "field": baseline_field,
                    "old": old_value,
                    "new": new_value,
                })
        if field_changes:
            changed.append({
                "politician_id": code,
                "name": api_row.get("HG_NM") or old_record.get("name") or "",
                "changes": field_changes,
            })

    return {
        "baseline_count": len(baseline_records),
        "api_count": len(api_rows),
        "matched_count": len(set(api_by_id) & set(baseline)),
        "new_codes": added,
        "missing_from_api_codes": removed,
        "changed_records": changed,
        "duplicate_code_count": len(duplicate_codes),
    }


def main() -> int:
    api_key = os.environ.get("ASSEMBLY_API_KEY", "").strip()
    if not api_key:
        print("오류: ASSEMBLY_API_KEY GitHub Secret이 설정되지 않았습니다.", file=sys.stderr)
        return 2
    if not BASELINE_PATH.exists():
        print("오류: data/politicians.json 기준 파일을 찾을 수 없습니다.", file=sys.stderr)
        return 2

    try:
        baseline_data = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
        if not isinstance(baseline_data, dict):
            raise RuntimeError("기준 JSON 형식이 객체가 아닙니다.")

        current_baseline = baseline_data.get("members", [])
        history_baseline = baseline_data.get("historical_terms", [])
        if not isinstance(current_baseline, list) or not isinstance(history_baseline, list):
            raise RuntimeError("기준 파일의 members 또는 historical_terms가 배열이 아닙니다.")

        result_sets: dict[str, list[dict[str, str]]] = {}
        api_totals: dict[str, int | None] = {}

        members_service_id = SERVICE_IDS["members"]
        print(f"members: 국회 API 조회 시작 (서비스 ID {members_service_id})")
        member_rows, member_total = fetch_all(members_service_id, api_key, "members")
        result_sets["members"] = member_rows
        api_totals["members"] = member_total
        print(f"members: {len(member_rows)}건 수신")
        homepage_service_id = SERVICE_IDS["homepage_lookup"]
        print(f"homepage_lookup: 의원 홈페이지 API 조회 시작 (서비스 ID {homepage_service_id})")
        homepage_rows, homepage_total = fetch_all(
            homepage_service_id, api_key, "homepage_lookup"
        )
        result_sets["homepage_lookup"] = homepage_rows
        api_totals["homepage_lookup"] = homepage_total
        print(f"homepage_lookup: {len(homepage_rows)}건 수신")

        history_service_id = SERVICE_IDS["historical_terms"]
        print(
            f"historical_terms: 의원별 이력 API 조회 시작 "
            f"(서비스 ID {history_service_id}, 기준 이력 {len(history_baseline)}건)"
        )
        history_rows, history_total = fetch_historical_terms_for_baseline(
            history_service_id, api_key, history_baseline
        )
        result_sets["historical_terms"] = history_rows
        api_totals["historical_terms"] = history_total
        print(f"historical_terms: {len(history_rows)}건 수신 및 개별 필터 확인")
                # Build a review-only candidate; never modify the published baseline.
        homepage_by_code = {}

        for row in result_sets["homepage_lookup"]:
            code = (row.get("NAAS_CD") or "").strip()
            if not code:
                continue
            if code in homepage_by_code:
                raise RuntimeError(f"홈페이지 API 중복 의원 코드: {code}")

            url = (row.get("NAAS_HP_URL") or "").strip()
            if url:
                parsed = urllib.parse.urlparse(url)
                if parsed.scheme in ("http", "https") and parsed.netloc:
                    homepage_by_code[code] = url

        candidate_data = json.loads(json.dumps(baseline_data))
        matched_count = 0
        url_count = 0

        for member in candidate_data["members"]:
            code = str(member.get("politician_id") or member.get("MONA_CD") or "").strip()
            if code not in homepage_by_code and code not in {
                (row.get("NAAS_CD") or "").strip()
                for row in result_sets["homepage_lookup"]
            }:
                raise RuntimeError(f"홈페이지 API에서 의원 코드를 찾지 못했습니다: {code}")

            matched_count += 1
            member["homepage_url"] = homepage_by_code.get(code, "")
            if member["homepage_url"]:
                url_count += 1

        if matched_count != len(current_baseline):
            raise RuntimeError("현역 의원 홈페이지 연결 건수가 기준 데이터와 일치하지 않습니다.")

        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        (OUTPUT_DIR / "politicians_homepage_candidate.json").write_text(
            json.dumps(candidate_data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        print(f"홈페이지 후보 파일 생성: {matched_count}명 확인, 주소 {url_count}개")
        
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

        comparisons = {
            "members": compare_kind("members", result_sets["members"], current_baseline),
            "historical_terms": compare_kind("historical_terms", result_sets["historical_terms"], history_baseline),
        }

        # Keep committee-role values as a separate observation. They are not
        # a replacement for the member's office/title field (`position`).
        committee_role_counts = Counter(
            tidy(row.get("JOB_RES_NM")) or "미기재"
            for row in result_sets["members"]
        )

        checked_at = datetime.now(timezone.utc).astimezone(ZoneInfo("Asia/Seoul")).isoformat(timespec="seconds")
        report = {
            "checked_at_kst": checked_at,
            "sources": SERVICE_IDS,
            "api_reported_totals": api_totals,
            "historical_query_mode": "per_existing_profile_with_required_parameters",
            "historical_baseline_profiles_checked": len(history_baseline),
            "comparisons": comparisons,
            "api_observations": {
                "members_committee_role_counts": dict(sorted(committee_role_counts.items())),
                "members_committee_role_note": (
                    "JOB_RES_NM은 위원회 내 역할(위원/간사/위원장 등)이며 "
                    "기준 파일의 position(국회의원)과 비교하지 않습니다."
                ),
            },
            "safety": {
                "public_data_file_modified": False,
                "repository_write_performed": False,
                "deployment_triggered": False,
                "personal_contact_fields_included": False,
                "approval_required_before_publication": True,
            },
        }

        # Sanitized snapshots contain only the explicit allow-list above.
        (OUTPUT_DIR / "current_members_api_safe_snapshot.json").write_text(
            json.dumps(result_sets["members"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        (OUTPUT_DIR / "member_homepage_api_snapshot.json").write_text(
            json.dumps(result_sets["homepage_lookup"], ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8"
        )
        (OUTPUT_DIR / "historical_terms_api_safe_snapshot.json").write_text(
            json.dumps(result_sets["historical_terms"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        (OUTPUT_DIR / "assembly_refresh_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

        lines = [
            "# 국회 의원정보 자동 갱신 확인 보고서",
            "",
            f"- 확인 시각(KST): {checked_at}",
            f"- 현역 API 수신: {len(result_sets['members'])}건 (전체 건수: {api_totals['members']})",
            f"- 과거 이력 API 수신: {len(result_sets['historical_terms'])}건 (전체 건수: {api_totals['historical_terms']})",
            "",
            "> 이 작업은 API 조회와 변경 보고서 생성만 수행했습니다. 공개 JSON을 수정하거나 커밋·배포하지 않았습니다.",
            "> 과거 이력 API는 필수 요청값 4개(HG_NM, PROFILE_SJ, MONA_CD, PROFILE_UNIT_CD)를 기준 파일의 원본 필드에서 가져와 기존 공개 프로필별로 조회했습니다.",
            "> 이력 조회는 현재 기준 파일에 이미 있는 프로필을 재확인합니다. 새로 퇴임한 의원의 이력 생성·공개는 자동으로 하지 않으며, 현역 API에서 빠진 의원 코드로 별도 검토합니다.",
            "",
        ]
        for kind, title in [("members", "현역 의원"), ("historical_terms", "과거 의원 이력")]:
            comp = comparisons[kind]
            lines += [
                f"## {title}",
                f"- 기준 파일: {comp['baseline_count']}건",
                f"- API: {comp['api_count']}건",
                f"- 코드 일치: {comp['matched_count']}건",
                f"- 신규 코드: {len(comp['new_codes'])}건",
                f"- API에서 찾지 못한 기존 코드: {len(comp['missing_from_api_codes'])}건",
                f"- 필드 변경 감지: {len(comp['changed_records'])}명",
                "",
            ]
            if comp["new_codes"]:
                lines.append("신규 코드: " + ", ".join(comp["new_codes"]))
            if comp["missing_from_api_codes"]:
                lines.append("API에서 찾지 못한 코드: " + ", ".join(comp["missing_from_api_codes"]))
            for record in comp["changed_records"]:
                lines.append(f"- {record['name']} ({record['politician_id']})")
                for change in record["changes"]:
                    lines.append(f"  - {change['field']}: {change['old']} → {change['new']}")
            lines.append("")
        lines += [
            "## 별도 관찰: 위원회 내 역할",
            "- JOB_RES_NM은 국회의원 신분/직책이 아니라 위원회 내 역할(위원·간사·위원장 등)입니다.",
            "- 이 값은 별도 집계하며 기준 파일의 position(국회의원)과 비교하지 않습니다.",
            "- 역할별 건수: " + ", ".join(
                f"{role} {count}건" for role, count in sorted(committee_role_counts.items())
            ),
            "",
            "## 다음 조치",
            "1. 이 보고서의 변경사항을 운영자가 확인합니다.",
            "2. 공식 원문과 추가 대조가 끝난 경우에만 후보 JSON을 갱신합니다.",
            "3. 승인된 변경만 별도 Pull Request로 공개합니다.",
            "",
        ]
        (OUTPUT_DIR / "README.md").write_text("\n".join(lines), encoding="utf-8")

        print("\n보고서 생성 완료: refresh-output/")
        print("주의: 공개 데이터 파일은 수정하지 않았습니다.")
        return 0
    except Exception as exc:
        # Do not print request URLs or credentials in error details.
        print(f"갱신 확인 실패: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
