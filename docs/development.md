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
