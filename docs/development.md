# 개발 및 운영 안내

이 문서는 `oph-changelog`를 로컬에서 조회, 검증, 빌드, 배포하는 방법을 정리합니다.

## 로컬 조회 (CLI)

Python 3.12 이상과 `uv`가 필요합니다. 저장소 최상위 디렉터리에서 실행합니다.

```sh
uv sync --locked
uv run pytest -q
uv run oph verify
uv run oph compile
uv run oph query --as-of 2026-10-15 --entity drug:aflibercept_2mg --indication disease:rvo
uv run oph query --as-of 2026-11-05 --entity disease:rvo
uv run oph query --as-of 2027-01-01 --code C05100 --facility 의원
```

- **대상 지정**: `--entity disease:rvo`처럼 질환 식별자로 조회할 수 있습니다. 약제와 적응증을 함께 지정하면 그 조합만 반환합니다.
- **진료일(`--as-of`)과 공개일(`--known-at`)**: `--as-of`는 진료일이며 유효 기간의 종료일 당일도 포함합니다. 기본 조회에서는 진료일 이후 공개된 심의사례도 함께 보여 줍니다. 예를 들어 `--as-of 2022-08-19 --indication disease:dme`에 `--known-at 2024-08-29`를 추가하면 이튿날 공개된 불인정 사례는 제외됩니다. 과거 기준은 수록된 고시와 첨부본을 기준으로 복원합니다.
- **근거와 상태 해석**: 각 결과의 `evidence`에는 고시 번호, 조항 위치, 원문 링크, SHA-256 해시가 들어갑니다. `unverified_gap`은 해당 조건의 공식 근거를 아직 확인하지 못했다는 뜻이며 비급여 판정을 의미하지 않습니다. `institution_specific`은 특정 기관에 한정된 사례입니다. 개별 약제의 등재 이력만으로 적응증별 급여 여부를 추정하지 않습니다.
- **수가 조회**: 심평원 일자별 수가표의 `C05100`, `C05101` 등을 수록했습니다. 기본값은 입원 1일, 기본 시간대, 본인부담 20%이며 `--stay-days`, `--modifier 야간공휴`, `--copay` 옵션으로 바꿀 수 있습니다. 총액과 보험자·본인부담액은 각각 원표에서 읽습니다. 다만 2023년 종합병원 야간·공휴일 20% 표에 빠진 두 질병군은 심평원 진료비 조회 결과로 보완했습니다. 조회 결과에는 총진료비와 본인부담금만 있어 보험자 부담금은 둘의 차액으로 표시합니다(`insurer_calculation`). 이 자료는 조회 결과를 생성한 2026년 12월 29일부터 확인할 수 있습니다. 기준점수와 환산지수의 곱은 비교용이며 실제 청구액이나 순이익을 뜻하지 않습니다.
- **개인 메모 결합**: 별도의 로컬 메모와 함께 조회하려면 [개인 메모 연결 안내](personal-overlay.md)를 참고하세요.

## 비공개 원천 보관과 누락 점검

`archive`는 원천 자료를 비공개로 보관하고 `audit-gaps`는 이 자료를 현재 체크아웃의 공개 원장과 대조합니다. 두 명령 모두 공개 데이터나 웹, D1, MCP를 갱신하지 않습니다. 검색 결과는 검토 후보이며 고시의 시행, 임상적 변화, 청구 가능 여부를 확정하지 않습니다.

### 처음 실행할 때

저장소 밖의 영구 보관 디렉터리를 `ARCHIVE_DIR`로 지정합니다. 원본과 검색 색인, 내려받은 목록, 감사 결과를 모두 비공개로 유지하세요. Git이 추적할 수 있는 위치와 빌드·배포 경로는 거부합니다. 기존 캐시가 있으면 해당 디렉터리를 `CACHE_DIR`로 지정합니다. 공공데이터포털은 `DATA_GO_KR_KEY`, 국가법령정보센터는 `MOLEG_OC`를 기존 수집기와 같은 방식으로 읽습니다. 키가 없는 원천은 `credential_unavailable`로 남습니다.

```sh
umask 077
test -n "$ARCHIVE_DIR" || exit 1
uv sync --locked
uv run oph archive --archive-dir "$ARCHIVE_DIR" --source drg --max-pages 2 --max-documents 20
uv run oph archive --archive-dir "$ARCHIVE_DIR" --source drg --fail-on-gap
uv run oph audit-gaps --archive-dir "$ARCHIVE_DIR" --source drg
```

`--source`를 생략하면 아래 여섯 그룹을 모두 훑습니다. 그룹명과 개별 원천명은 반복 지정할 수 있습니다. 전체 수집은 여러 번 나눠 진행할 수 있고 저장 공간과 시간이 많이 듭니다. `--max-pages`는 조회 조건별 페이지 수, `--max-documents`는 원천별 게시물·첨부 요청 대상 수를 제한합니다. `--max-documents 0`은 목록만 수집합니다. 여러 날 걸리는 수집을 이어갈 때 `--max-pages 0`은 기존 보관소에서 문서 대기열만 처리합니다. 목록 확인 시각은 갱신하지 않으며 대기열을 모두 처리해도 `queue_only`로 표시합니다. 새 공고를 확인하려면 페이지 제한을 빼고 실행하세요. 같은 보관소에는 한 번에 한 프로세스만 기록할 수 있습니다. 감사와 검색은 수집 중에도 일관된 읽기 전용 스냅샷을 사용합니다.

| 그룹         | 조회 범위와 해석                                                                                                                                                                                                                                                                                                                                                                           |
| ------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `drg`        | 심평원 구 공지 목록, 현 게시판과 보험인정기준 자료실의 질병군 공지, 직접 확인할 과거 공고와 설명 자료를 조회합니다. 일자별 ZIP과 개별 통합문서에서 C05 계열의 지급 행과 과거 숫자 코드의 지급 행을 나눠 집계합니다. 설명 PDF, 점수표, 코드 이름만 나열한 파일은 원 수가표로 세지 않습니다.                                                                                                 |
| `hira`       | 공개심의사례, 심사지침, 고시, 행정해석, 심사사례지침, 항암제공고 탭을 각각 조회합니다. 공개심의사례와 심사사례지침은 원문과 첨부를 저장하거나 전문 색인하지 않고 식별자, 해시, 일치 단서만 남깁니다.                                                                                                                                                                                       |
| `mohw`       | 복지부 법령 게시판에서 제목·미리보기와 제도·수가 분류로 우선순위를 정하고, 나머지 게시물의 첨부까지 차례로 확인합니다. 복지부 전자공청회와 국민참여입법센터의 행정예고를 각각 조회합니다. 전자공청회는 기간 필터가 실제 반영됐는지 검증하고 세션 정보와 참여 의견이 섞인 화면은 저장하지 않습니다. 공개 첨부는 별도로 수집합니다. 국민참여입법센터의 기관 검색에는 소속 기관도 포함됩니다. |
| `mfds`       | 의약품안전나라의 안과용제 분류, ATC, 제형·품목명, 효능·효과, 기존 품목, 변경명령의 현행·구 게시판과 안전성 서한을 조회합니다. 의료기기안심책방의 품목명별 허가 정보와 공개 뷰어의 파일, 식약처 공지·공고, 안전성 서한·환자안전 정보를 대조합니다. 공지나 사전예고가 곧 변경명령을 뜻하지 않습니다. 품목의 허가일과 상세 정보의 관찰 시점도 다릅니다.                                       |
| `data_go_kr` | 약제급여목록과 비포괄 행위수가는 숫자·영문 코드 첫 글자별로 조회합니다. 검사와 수술은 안과 코드 범위에 속한 가산·세부 코드도 확인합니다. 치료재료는 부분 코드 조회가 되지 않아 안과 관련 중분류, 혼합 분류, 품목명과 개별 코드를 사용합니다. 원 응답과 선별한 코드 행을 함께 보관합니다. 적용일이 없는 행은 미상으로 둡니다.                                                               |
| `law`        | 국가법령정보센터에서 관련 법령명과 행정규칙명별로 연혁을 조회합니다. 한 공포번호 아래 여러 시행일이 있으면 각 판본을 구분합니다. 목록 응답이 인증 정보를 되돌려줄 수 있어 목록 원본은 해시와 식별 정보만 남깁니다.                                                                                                                                                                         |

법령·행정규칙은 XML 본문과 별표·서식의 원본 및 PDF 링크를 판본별로 보관합니다. 행정규칙의 별첨과 별표는 본문에 내용이 없는 경우도 있어 파일까지 확인합니다. 법령의 별표·서식은 본문이 비었거나 안과 단서가 있으면 파일을 받고, 나머지는 링크를 `listed`로 남깁니다. `--offline`으로 보관한 XML에서 링크를 다시 찾을 수 있습니다. 새로 발견한 파일은 다음 온라인 실행에서 받습니다.

나눠서 받을 때에는 공개 근거가 인용한 복지부 게시물과 첨부를 우선합니다. 의료기기는 품목 허가 정보를 먼저 확인하고 주의사항 등 부속 파일을 이어서 받습니다. 일반 안경·안경렌즈보다 근시 진행 억제용 안경렌즈와 수술·진단 기기를 먼저 조회합니다. 의약품 변경명령을 받을 때 기존에 수집한 안과 품목의 주성분은 순서를 정하는 데만 사용합니다.

전신약은 효능·효과란으로도 찾습니다. 식약처 변경이력은 각 판본의 제목과 본문을 함께 색인합니다. 같은 날짜가 여러 번 나오면 검색 위치에 `[2]`, `[3]`처럼 해당 화면의 표시 순번을 붙입니다. 순번만으로 정정 관계를 판단하지 않습니다. 품목 허가 화면의 보험약가에 적힌 포장별 코드는 약제급여목록과 대조합니다. 두 원천을 함께 수집하면 응답 순서와 관계없이 대조하며, 따로 받았을 때는 `--offline --source hira_drug_price_api`로 기존 응답에 새 품목 정보를 적용할 수 있습니다. `audit-gaps`의 `permit_price_codes`에서 품목기준코드와 일치·미확인 내역을 볼 수 있습니다. 이 연결만으로 특정 적응증의 급여 여부를 판정할 수 없습니다.

의료기기는 식약처 [품목 분류표](https://www.mfds.go.kr/brd/m_211/view.do?seq=14875) 별표 1과 [후속 개정](https://www.mfds.go.kr/brd/m_207/view.do?seq=15148)을 대조해 검영기, 쉬머스트립처럼 이름에 ‘안과’가 없는 품목도 조회합니다. 분류표의 품목명은 검색 단서입니다. 실제 허가 여부와 변경 내역은 품목별로 확인해야 합니다.

조회어·코드와 게시판 선택은 [공고](../src/oph_changelog/archive/boards.py), [식약처](../src/oph_changelog/archive/mfds.py), [공공 API와 연혁](../src/oph_changelog/archive/services.py)에서 확인할 수 있습니다. 각 기관이 현재 노출하는 조회 범위에는 한계가 있습니다. 비공개·삭제 자료, 다른 명칭으로 등록된 자료, 질병군 단서가 첨부에만 있는 심평원 일반 공지는 남은 사각지대입니다.

### 이어받기와 무결성 확인

완료한 목록은 한국 날짜 기준 같은 날에는 다시 받지 않습니다. 이전에 제목만 확인한 게시물도 현재 수집 조건에 해당하면 대기열에 올립니다. 다른 날에는 목록을 새로 확인하고, 새 항목과 목록이 바뀐 항목 및 실패분을 처리합니다. 중간에 끊기면 같은 명령으로 마지막으로 확정한 페이지 다음부터 진행합니다. 조회 도중 총건수가 달라지거나 페이지가 반복되면 해당 조건을 실패로 남기고 다음 실행에서 처음부터 다시 조회합니다. 목록이 실패해도 기존 자료는 보존합니다. 제목이나 URL이 그대로인 첨부의 내용까지 다시 확인하려면 `--refresh`를 사용합니다. 같은 포털의 요청은 순차적으로 보내며 일시적 오류에는 대기 시간을 늘립니다. 다른 정기 수집과 겹치지 않게 실행하세요.

```sh
uv run oph archive --archive-dir "$ARCHIVE_DIR" --offline --cache-dir "$CACHE_DIR"
uv run oph archive --archive-dir "$ARCHIVE_DIR" --offline --fail-on-gap
uv run oph audit-gaps --archive-dir "$ARCHIVE_DIR" --manifest > "$ARCHIVE_DIR/manifest.tmp" &&
  mv "$ARCHIVE_DIR/manifest.tmp" "$ARCHIVE_DIR/manifest.jsonl"
```

새 체크아웃에서도 같은 `ARCHIVE_DIR`을 지정하면 됩니다. 첫 명령으로 네트워크 요청 없이 보관소를 열어 원천별 대기·실패 건수와 추출 오류를 확인합니다. 두 번째 명령은 정기 수집이 끝난 뒤 다음 수집까지 여유가 있을 때만 실행하세요. 아래 예시는 식약처 의약품 허가와 복지부 고시를 각각 최대 20건 처리합니다.

```sh
uv run oph audit-gaps --archive-dir "$ARCHIVE_DIR" |
  jq '.sources | map_values({inventory, failures, extraction_gaps, unscanned_partitions})'
uv run oph archive --archive-dir "$ARCHIVE_DIR" --max-pages 0 --max-documents 20 \
  --source mfds_drugs --source mohw_notices
```

이어받을 기준은 보관소의 DB입니다. 내보낸 목록을 다시 가져올 필요가 없습니다. 수집을 중단했다면 프로세스가 종료된 뒤 다시 실행하세요. 중단 시점에 완료하지 못한 요청은 반복될 수 있습니다. `failed`는 원천에 다시 요청할 항목이고, 저장된 원본의 추출 오류는 로컬 도구를 점검한 뒤 `--offline`으로 재시도합니다. 목록 자체가 빠졌거나 실패한 경우에는 해당 원천의 `--max-pages 0`을 해제해야 합니다.

- 캐시는 공개 근거의 SHA-256과 일치하는 파일 또는 공식 원문 URL을 `파일명.url`에 기록한 파일만 식별합니다. 출처가 모호한 파일은 파일명만으로 연결하지 않습니다. 심평원의 여러 게시판이 같은 주소 형식을 씁니다. 원장을 통해 출처를 확인할 수 없는 심평원 팝업과 첨부는 우선 심의자료로 취급합니다. 게시판을 확인한 뒤 `--offline --source hira --cache-dir "$CACHE_DIR"`로 다시 대조하면, 고시 등으로 식별된 파일의 임시 분류는 이력으로 남습니다. 복지부 검색 결과는 게시물로 가져오지 않습니다. 한 주소에 여러 판본이 있으면 모두 보존하고, 어느 것이 현재판인지는 온라인에서 다시 확인합니다. 온라인 실행에 `--cache-dir`을 붙이면 확인한 파일을 재사용합니다. `--offline`은 네트워크 요청 없이 보관한 원본과 목록 해시를 확인하고 의존성 문제 등으로 빠진 색인을 다시 시도합니다. 공공 API의 경우 완료한 조회의 원 응답을 다시 읽고, 새로 식별한 코드를 해당 페이지의 원래 수집 시각으로 색인합니다. 안과 용어 판별 규칙이 바뀌면 저장된 본문을 다시 대조합니다. 분류 오류로 확인된 코드는 검토 후보에서 제외하고 기존 관찰 이력은 남깁니다. 원문을 보관하지 않는 자료는 온라인에서 다시 확인해야 합니다. 심평원의 수가·기준 책자는 공개 근거의 해시와 일치하는 캐시만 대조하며, 심의사례집에는 원문 보관 제한을 적용합니다.
- `objects/`에는 같은 SHA-256의 파일이 한 번만 저장됩니다. `archive.db`에는 원천별 목록과 페이지, 게시물·첨부의 관계, 이전 판본, FTS5 검색 색인과 검토 기록이 있습니다. `--manifest`는 조회 상태, 페이지, 항목별 출처 페이지, 목록과 판본을 JSON Lines로 내보냅니다. `origin=index`의 해시는 정규화한 행의 해시이고 원 응답의 해시는 `page_sha256`입니다. `local_import`의 시각은 원래 수집 시각이 알려지지 않은 캐시를 가져온 시각입니다.
- 옛 기준수가 TXT는 UTF-8과 CP949로 읽습니다. 한컴 XML(HWPML)은 본문·표의 글자만 읽습니다. HWP·HWPX는 `rhwp export-text --json`과 `rhwp export-tables --json`을 모두 사용합니다. ZIP은 CP949와 UTF-8 파일명을 지원합니다. 예전 식약처 자료의 ALZ에는 `lsar`와 `unar`, DOC에는 `textutil` 또는 `antiword`, 구형 PPT에는 Apache Tika 4의 `tika` 명령이 필요합니다.
- PDF를 기본 도구로 읽지 못하면 Poppler의 `pdftotext`로 해당 쪽을 다시 읽습니다. 문자가 깨진 쪽은 `unmapped_glyph`로 표시하고 읽을 수 있는 글자와 이후 쪽은 계속 색인합니다. 이미지와 스캔한 쪽을 OCR로 읽으려면 `pdftoppm`과 한국어·영어 데이터가 설치된 Tesseract가 필요합니다. 도구를 설치하고 `--offline`을 실행하면 개별 PDF와 이미지에서 누락된 쪽만 병렬로 인식하고 한 프로세스가 결과를 기록합니다. `ocr_no_text`는 인식을 시도했지만 읽은 문자가 없다는 뜻입니다. `ocr:` 위치는 원본을 열어 확인하세요. OCR에서 읽은 고시번호는 대조에 쓰지 않습니다.
- 암호화된 HWPX는 `encrypted_document`, DocumentSafer 보호 파일은 `protected_document`로 표시합니다. 두 경우 모두 본문을 색인하지 않습니다. 원문 보관이 제한된 심의자료는 본문·파일을 남기지 않습니다. 읽지 못한 쪽이 있어도 해시와 검토 단서를 보존하고 추출 오류는 유형별로 셉니다. 기존 캐시 파일의 오류는 같은 `--cache-dir`을 지정해 오프라인으로 다시 확인하세요.
- `requests`와 `requests_by_source`는 이번 실행에서 재시도·실패를 포함해 요청한 횟수를 호스트별·원천별로 집계합니다. 같은 호스트에 여러 서비스가 있으니 각 API의 일일 한도와 비교하세요. 기관이 계정 전체에 집계한 사용량은 별도로 확인해야 합니다.
- `coverage_gap`은 조회 실패, 수집 한도, 미처리 항목 또는 추출 문제를 뜻합니다. `--fail-on-gap`은 결과를 출력한 뒤 이 상태에서 실패 코드로 종료합니다. `cache_only`는 로컬 검사 결과입니다. `no_change`와 원천별 `complete`는 지정한 조회 조건과 확인 시점에만 해당합니다. 과거 전체의 무변경이나 전수 확보를 보장하지 않습니다.

### 누락 후보 검토

```sh
uv run oph audit-gaps --archive-dir "$ARCHIVE_DIR" > "$ARCHIVE_DIR/audit.json"
uv run oph audit-gaps --archive-dir "$ARCHIVE_DIR" --source mohw --search "2017-222"
uv run oph audit-gaps --archive-dir "$ARCHIVE_DIR" --search "BI0200EB"
uv run oph audit-gaps --archive-dir "$ARCHIVE_DIR" --drop "$CANDIDATE_ID" --reason "$REASON"
uv run oph audit-gaps --archive-dir "$ARCHIVE_DIR" --restore "$CANDIDATE_ID"
```

`sources`에서 조회별 총건수와 실제 확인 건수, 날짜 범위, 미조회 조건과 오류를 먼저 보세요. `latest_listing.rows`는 조회 조건마다 마지막으로 저장한 목록의 행 수를 더한 값이고, `unique_entries`는 안과 선별 전에 중복을 제거한 식별자 수입니다. 중간에 막힌 조회는 저장을 마친 페이지만 셉니다. `inventory`는 게시물·첨부, 선별한 API 행과 과거 이력의 상태를 보여 줍니다. `listed`는 목록만 확인한 항목, `metadata_only`는 원문 보관을 제한한 항목, `non_document`는 동영상·코덱 등 색인 대상이 아닌 파일, `prior_only`는 이전 목록에서만 확인한 항목입니다. `queued`와 `failed`는 확인이 끝나지 않았습니다. `failures`는 원천별 실패 사유와 건수이고 `problems`에는 파일별 오류가 나옵니다. HTTP 응답이 정상이더라도 중간에 끊긴 전송은 `incomplete_transfer`로 남습니다.

`by_year`는 게시일, 게시일이 없으면 적용일로 집계합니다. `gold.scope`는 공개 근거 총수, 이번에 대조한 수, 여섯 그룹에 매핑되지 않은 출처별 수를 구분합니다. `gold.by_year`와 `gold.missing`은 공개 근거를 기준으로 동일한 공식 URL과 SHA-256이 보관 이력에 있는지 보여 줍니다. `gold.missing[].observations`에서 주소를 찾지 못한 경우(빈 목록)와 같은 주소에서 확인한 다른 해시, 대기 또는 실패 상태를 구분합니다. 심평원 심의 팝업은 회의일·순번·등록번호로 주소를 대조합니다. 등록번호 앞의 0만 다른 링크라도 원본 해시가 다르면 같은 판본으로 세지 않습니다. `gold.codes`는 공개 코드와 API에서 실제 관찰한 전체 코드를 정확히 대조합니다. 기본 코드가 같아도 가산 코드까지 일치해야 합니다. `not_observed`는 해당 조회에서 확인하지 못했다는 뜻이며, 삭제나 급여 중단을 판정하지 않습니다. `drg.years`는 수가표 기준일에 따라 공개 수가와 분리해 비교합니다. `zip_files[].observations`에서 같은 주소의 교체 전 파일(`previous`)과 캐시에서만 확인한 파일(`cache_only`)을 구분합니다. `standalone_files`에는 개별 통합문서에서 찾은 C05 일자별 행을 집계합니다. `basis`에는 연도, 월, 일 중 자료에서 확인한 범위까지 기록합니다. 한 게시물에 서로 다른 적용 월이 있으면 연도까지만 표시할 수 있습니다.

`numeric_files`는 옛 심평원 일자별 수가표에서 39로 시작하는 숫자 코드(선행 0 제외)의 지급 행을 따로 보여 줍니다. `lens_labels`에는 **같은 통합문서**에서 해당 코드와 수정체·백내장 명칭을 대조한 셀만 기록합니다. 이름이 없는 행을 수정체 수술로 보거나 옛 코드를 C05와 동일시하지 않습니다. `numeric_rows_only`는 그해에 숫자 코드 행만 찾았다는 뜻입니다. `unverified`는 두 종류의 일자별 행을 모두 확인하지 못한 해입니다. 예를 들어 [1999년 9월 적용분](https://www.hira.or.kr/rc/drug/insuadtcrtr/bbsView.do?pgmid=HIRAA030069000410&brdScnBltNo=4&brdBltNo=47391&isPopupYn=Y)은 게시일이 2003년이고, 지급 표에는 총액 없이 보험자와 환자 부담 행이 있습니다.

[2013년 7월](https://www.hira.or.kr/rc/drug/insuadtcrtr/bbsView.do?pgmid=HIRAA030069000410&brdScnBltNo=4&brdBltNo=49721&isPopupYn=Y)과 [2014년 1월](https://www.hira.or.kr/rc/drug/insuadtcrtr/bbsView.do?pgmid=HIRAA030069000410&brdScnBltNo=4&brdBltNo=49833&isPopupYn=Y)의 원표는 각각 심평원 자료실의 일자별수가 ZIP에 있습니다. 두 자료의 붙임 34에서 기준점수와 단가를, 붙임 3에서 본인부담 20% 기본 시간대의 10원 미만 절사 일자별 행을 확인할 수 있습니다. [심평원 설명 자료 10쪽](https://www.hira.or.kr/cms/participation/05/01/01/__icsFiles/afieldfile/2014/06/10/b.pdf#page=10)의 수정체 수술 예시 금액은 입원 1일 지급액으로 쓰지 않습니다.

ZIP 하나에 모든 코드가 있어도 특정 조건의 시트에서는 빠질 수 있습니다. `codes_not_observed_by_sheet`는 같은 ZIP에서 C05 일자별 행을 확인한 통합문서·종별·코드 조합을 대조해 빠진 조합을 보여 줍니다. 예를 들어 [2023년 1월 적용분](https://www.hira.or.kr/bbsDummy.do?brdBltNo=10050&brdScnBltNo=4&pgmid=HIRAA020002000100)의 야간·공휴일 본인부담 20% 표에서 종합병원 시트는 126행부터 시작해 C05 행이 없습니다. 다른 종별 금액으로 빈칸을 채우지 않습니다. `day_header_gaps`는 입원일 머리글이 어긋난 위치를 표시합니다. [2010년 1월 적용분](https://www.hira.or.kr/rc/drug/insuadtcrtr/bbsView.do?pgmid=HIRAA030069000410&brdScnBltNo=4&brdBltNo=48973&isPopupYn=Y)의 일부 시트에서는 89일과 91일 사이의 CN1에 80일이 반복됩니다. [2012년 7월 적용분](https://www.hira.or.kr/rc/drug/insuadtcrtr/bbsView.do?pgmid=HIRAA030069000410&brdScnBltNo=4&brdBltNo=49502&isPopupYn=Y)의 붙임 12 병원 시트 F1이 한 예입니다. 이 점검으로 해당 ZIP 전체에 없는 조건이나 모든 입원일의 금액까지 검증할 수는 없습니다.

`candidates`와 `--search`에서는 제목, 날짜, 본문, 시트·셀과 이전 판본을 확인할 수 있습니다. 일자별 수가표가 새로 게시됐다는 이유만으로 백내장 수가가 달라졌다고 판단하지 않습니다. 발령번호 오기, 정정문이 인용한 다른 고시, 같은 시행일의 서로 다른 공고는 별지와 원문을 확인합니다. `related_events`는 인용 후보일 뿐입니다. 검토에서 제외한 후보는 해당 판본에만 숨기며 원문이나 첨부가 바뀌면 다시 표시합니다.

## 웹과 Worker 로컬 실행

먼저 `uv run oph compile`로 빌드 산출물을 만들어야 합니다. 웹과 Worker에는 Node.js 24와 npm을 사용합니다.

```sh
cd web
npm ci
npm run build
npx playwright install chromium
npm run test:ui
npm run preview
```

미리보기 서버에서 분야별 페이지를 열고 진료일을 바꾸면 상단 대조표와 수가표가 해당 시점에 맞춰 갱신됩니다. 하단 해설은 각 문서에 표시된 기준일에 맞춰 작성되어 있으며, 원문 번호를 누르면 출처와 첨부 버전을 볼 수 있습니다.

별도 터미널에서 아래 명령을 실행하면 로컬 D1과 Worker API를 시험할 수 있습니다. `d1-schema.sql`은 빈 DB에서 처음 한 번만 실행합니다.

```sh
cd worker
npm ci
npm run typecheck
npm test
npx wrangler d1 execute DB --local --file ../build/d1-schema.sql
npx wrangler d1 execute DB --local --file ../build/d1.sql
npx wrangler dev --local
```

Worker 서버가 열리면 다음 경로로 확인할 수 있습니다.

- `GET /api/health`: 상태 확인
- `GET /api/as-of?entity_id=disease:rvo&as_of=2026-11-05`: 시점별 기준 조회
- `GET /api/as-of?code=C05100&as_of=2027-01-01`: 시점별 수가 조회
- `POST /mcp`: 읽기 전용 MCP 엔드포인트 (Streamable HTTP)

Astro 미리보기는 정적 페이지만 제공합니다. 배포 환경에서는 Cloudflare Pages Functions가 `/api/*`와 `/mcp` 요청을 Worker로 전달합니다.

## 검증과 빌드 산출물

증분 후보 수집(`oph fetch-signals`)은 `--state <경로>`와 `--receipt <경로>`를 지정하면 출처별 마지막 성공 시각과 중복 구간(`--overlap-days`, 기본 2일)을 기준으로 필요한 페이지까지 순회해 영수증(`schema_version: 1`)을 기록한다. 필수 출처가 실패하거나 `--max-pages` 한도에 걸려 `coverage_gap`이 생기면 해당 출처의 `last_success_at`을 전진시키지 않으며 `is_clean_no_op`을 `false`로 유지한다. 실패한 출처나 분할 쿼리만 다시 실행할 때는 `--retry-failed`를 사용한다. 상태 파일과 영수증은 Git 추적 경로 밖에 둔다.

`oph verify`는 출처와 저작권 범위, 유효 기간 중복, 고시 중복과 조항 변경 분류, 수집 상태, D1 쓰기 한도, 실제 안과 사례 검증을 수행합니다. 로컬에 원본 첨부파일이 없는 환경에서는 테스트용 입력과 검증된 수치로 파서를 시험하고, 원본이 있으면 해시와 추출 결과까지 대조합니다. HWP 실물 파일을 시험하려면 `rhwp export-tables --json`을 지원하는 `rhwp`가 필요합니다.

`oph compile`은 다음 산출물을 로컬에 생성하며 원격 D1에는 접속하지 않습니다.

- `build/oph-changelog.db` (SQLite FTS5)
- `build/parquet/`
- `build/d1-schema.sql`, `build/d1.sql`, `build/d1-reserve.sql`
- `build/web/reference.json`, `build/web/fees.json`

처음 빌드할 때는 빈 DB를 기준으로 전체 SQL을 만듭니다. 이후에는 직전에 동기화한 SQLite 사본을 `--previous <경로>`로 넘기면 기본 키 기준으로 바뀐 행만 계산합니다. 변경 건수는 SQL이 갱신할 데이터 행 수입니다. 쓰기량은 각 행을 테이블과 해당 인덱스에 모두 기록한다고 가정해 보수적으로 계산합니다. 기존 D1은 실제로 배포된 인덱스 구성과 새로 추가할 열을 기준으로 계산합니다. 빈 DB는 테이블과 인덱스를 만드는 비용까지 포함합니다.

기본 검증은 네트워크를 쓰지 않습니다. 공개할 첨부파일 링크를 실제로 점검할 때는 자료 ID를 지정해 실행합니다.

```sh
uv run oph verify --recheck mohw-222-annex mohw-222-comparison
uv run oph verify --recheck mohw-2020-252-glaucoma
```

`--recheck`는 지정한 파일을 메모리로 내려받아 SHA-256을 대조하고, 다운로드 실패와 원문 불일치를 구분해 보고합니다. 치료재료 목록(XLSX)은 등록된 시트명과 셀 주소에서 인용 값까지 확인하며, 구형 XLS 파일은 해시만 대조합니다.

새 해설을 추가할 때는 `content/topics/` 파일의 frontmatter에 분야, 용어 식별자, 기준일을 적고 본문 문단마다 `{{rvo-2026}}` 형식으로 근거를 연결합니다. 변경 이력에 표시할 짧은 제목은 `content/events.yaml`에 적습니다. 원문 파일 자체는 저장소에 넣지 않고 공개 링크, SHA-256, 조항 위치만 기록합니다.

## CI와 배포

로컬 `uv run pytest -q`는 `pyproject.toml` 기본값으로 `pytest-xdist`(`-n auto --maxprocesses=8 --dist worksteal`)를 사용하며, 직렬 디버깅이 필요할 때는 `uv run pytest -n 0`으로 실행합니다.

PR에서는 GitHub Actions `Verify` 워크플로가 Python 린트·검증·병렬 테스트, 빌드, 웹 빌드와 Playwright 브라우저 검증, Worker 테스트를 필수 체크(`verify`)로 실행합니다. `main` 브랜치에 머지하면 검증을 통과한 SQLite와 Parquet 묶음을 GitHub Releases에 게시합니다. `CLOUDFLARE_API_TOKEN`과 `CLOUDFLARE_ACCOUNT_ID` 시크릿이 모두 설정돼 있으면 이어서 Cloudflare에 배포하며, 이때 이름이 `oph-changelog`인 D1 데이터베이스와 Pages 프로젝트가 미리 준비되어 있어야 합니다.

배포 시에는 현재 D1 상태를 내려받아 변경분만 반영합니다. 이 과정에서 잠시 DB 응답이 지연될 수 있습니다. 변경이 있을 때만 `d1-reserve.sql`을 데이터보다 먼저 실행합니다. D1 전용 `oph_sync_budget`에 인덱스·스키마·집계 비용을 포함한 배포별 예상 쓰기량을 UTC 날짜별로 더합니다. 합계가 5만 행에 이르면 `daily_write_limit`에서 중단합니다. 다음 UTC 날짜에 최신 배포 작업을 다시 실행하면 됩니다. [Cloudflare 일일 한도](https://developers.cloudflare.com/d1/platform/pricing/)는 한국 시간 오전 9시에 갱신됩니다. 이 집계에는 배포 절차 밖에서 직접 쓴 행이나 계정의 다른 데이터베이스는 포함되지 않습니다. 로컬 빌드와 테스트는 외부에 게시하지 않습니다.

## 저장소 구조

```text
oph-changelog/
├── VISION.md              # 프로젝트 목표, 원칙, 완료 기준
├── AGENTS.md              # 에이전트 작업 규칙 및 리뷰 기준
├── docs/                  # 개발, 운영, 로컬 메모 연결 문서
├── data/                  # 스키마를 검증하는 데이터 파일 (YAML, JSONL, CSV)
│   ├── ontology/          # 안과 정규 Entity 사전 (질환, 약제, 행위/DRG, 기기, 지표)
│   ├── events/            # PolicyEvent와 공식 첨부본(Artifact) 해시 및 버전
│   ├── evidence/          # 출처와 인용 위치(claim_spans)가 포함된 EvidenceItem
│   ├── assertions/        # 진료일·공개일 기준 대조 Assertion과 심의사례 연결
│   └── fees/              # DRG, 행위, 약가 시계열 CSV 및 산출 조건
├── content/               # 해설 Markdown 및 변경 이력 제목
├── src/oph_changelog/     # Python(uv) 파서, 검증기, DB 빌더, CLI
├── tests/                 # 불변식(invariants) 및 안과 사례 recall 테스트
├── web/                   # Astro 정적 웹 및 차트
└── worker/                # Cloudflare Workers 및 D1 (/mcp, /api/as-of)
```
