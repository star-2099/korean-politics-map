# 국민의 정치지도 — 국회의원 데이터 검색 v2

## 파일
- `index.html`: 이름·정당·시도·선거구 검색 화면
- `data/politicians.json`: 국회의원 데이터 파일(현재 빈 배열)

## 데이터 입력 규칙
`members` 배열에 다음 형식으로 레코드를 추가합니다.

```json
{
  "politician_id": "국회 또는 운영체계에서 부여한 안정적인 식별자",
  "term_id": "임기를 구분하는 고유 식별자",
  "name": "공식 자료에서 확인한 이름",
  "party": "공식 자료에서 확인한 정당명 또는 무소속",
  "region": "시·도",
  "district": "선거구명",
  "position": "국회의원",
  "term_start": "YYYY-MM-DD 또는 확인된 날짜",
  "term_end": null,
  "official_profile_url": "공식 의원 프로필 URL",
  "source_url": "이 레코드의 근거가 되는 공식 원문 URL",
  "source_organization": "자료 제공 기관",
  "source_checked_at": "YYYY-MM-DD",
  "verified_at": "YYYY-MM-DD",
  "verification_status": "officially_verified",
  "publish_status": "published"
}
```

- 위의 설명 문구는 예시용 자리표시자이며 실제 데이터로 입력하지 마세요.
- `politician_id`와 `term_id`는 이름으로 만들지 말고, 공식 식별자가 있으면 그것을 사용하고 없으면 운영자가 중복되지 않게 부여합니다.
- 당적·선거구·임기는 기준일을 확인하고 기록합니다. 변경 이력은 별도 보존합니다.
- `verification_status`가 `officially_verified`이고 `publish_status`가 `published`인 레코드만 사이트 검색 결과에 표시됩니다.
- 자료가 없거나 확인되지 않은 값은 추정하지 말고 `null` 또는 빈 문자열로 둡니다.
- 공개 전 반드시 원문 링크를 열어 대조하고 운영자가 승인합니다.

## 공식 출처 후보
1. 국회 국회사무처_국회의원 정보 통합 API
   https://www.data.go.kr/data/15126133/openapi.do
2. 중앙선거관리위원회_당선인 정보 API
   https://www.data.go.kr/data/15000864/openapi.do
3. 대한민국 국회
   https://www.assembly.go.kr/

API 상세 요청 변수·응답 필드는 각 서비스의 최신 활용가이드에서 확인한 후 매핑하세요. 이 프로젝트는 API 응답 필드명을 확인하지 않은 상태에서 임의로 API 자동 연동을 가정하지 않습니다.
