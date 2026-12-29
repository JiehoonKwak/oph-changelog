# oph-changelog

한국 안과 임상의가 진료일에 맞춰 임상 근거, 식약처 허가, 건강보험 급여 기준과 심의사례, 실제 진료 관행을 대조할 수 있도록 만든 공개 기준서입니다.

- **라이브 웹사이트**: [https://eyechangelog.floaters.dev](https://eyechangelog.floaters.dev)
- **고임팩트 변경 피드 (Atom)**: [https://eyechangelog.floaters.dev/feed.xml](https://eyechangelog.floaters.dev/feed.xml)
- **공개 MCP 엔드포인트**: `POST https://eyechangelog.floaters.dev/mcp` (Streamable HTTP, 읽기 전용)

망막부터 안종양·외상까지 9개 분야의 해설을 읽고, 같은 질환의 기준이 진료일에 따라 어떻게 달라지는지 조회할 수 있습니다. 허가와 급여를 따로 표시하고, 급여 기준의 수치를 충족해도 불인정된 사례가 있으면 함께 보여 줍니다. 조회 결과가 없거나 미확인으로 표시된 경우에는 비급여라고 단정할 수 없습니다.

> **안내**: 본 저장소와 웹사이트는 공식 원문을 구조화·대조한 참고 자료입니다. 실제 진료 및 요양급여 청구 판단은 반드시 시술·진료 시점의 보건복지부 고시 원문, 심평원 기준, 식약처 허가사항을 최종 확인하세요.

---

## 로컬에서 실행하기

Python 3.12 이상과 `uv`가 필요합니다. 저장소 최상위 폴더에서 실행하세요.

```sh
uv sync --locked
uv run pytest -q
uv run oph verify
uv run oph compile
uv run oph query --as-of 2026-10-15 --entity drug:aflibercept_2mg --indication disease:rvo
uv run oph query --as-of 2026-11-05 --entity disease:rvo
uv run oph query --as-of 2027-01-01 --code C05100 --facility 의원
```

- **질환명으로 찾을 때**는 `--entity disease:rvo`처럼 입력합니다. 약제와 적응증을 함께 지정하면 그 조합만 조회합니다.
- **진료일과 공개일**을 구분합니다. `--as-of`는 진료일입니다. 종료일 당일도 유효 기간에 포함합니다. 기본 조회에서는 이후 공개된 심의사례도 함께 보여 줍니다. 예를 들어 `--as-of 2022-08-19 --indication disease:dme`에 `--known-at 2024-08-29`를 더하면 이튿날 공개된 불인정 사례는 표시되지 않습니다. 이력은 수록한 고시와 첨부본을 기준으로 복원합니다.
- **근거와 적용 범위**는 각 결과의 `evidence`에서 확인할 수 있습니다. 고시 번호, 조항 위치, 원문 링크와 SHA-256을 함께 제공합니다. `unverified_gap`은 해당 조건의 근거를 확인하지 못했다는 뜻입니다. `institution_specific`은 특정 기관의 사례입니다. 개별 약제의 등재 이력만으로 특정 적응증의 급여 여부를 판단하지 않습니다.
- **수가**는 심평원 일자별 수가표의 C05100·C05101을 수록했습니다. 기본값은 입원 1일, 기본 시간대, 본인부담 20% 표입니다. `--stay-days`, `--modifier 야간공휴`, `--copay`로 바꿀 수 있습니다. 총액과 보험자·본인부담액은 각각 원표에서 읽습니다. 단, 2023년 종합병원 야간·공휴일 20% 표에 빠진 두 질병군은 심평원 진료비 조회 결과로 보완했습니다. 총진료비와 본인부담금만 제공돼 보험자 부담금은 두 금액의 차액입니다(`insurer_calculation`). 이 조회 결과는 생성일인 2026년 12월 29일부터 확인 가능한 자료로 처리합니다. 기준점수와 환산지수의 곱은 비교용이며 실제 청구액이나 순이익을 뜻하지 않습니다.
- **개인 메모**를 함께 보려면 [로컬 메모 연결 방법](docs/personal-overlay.md)을 참고하세요.

## 웹과 공개 API의 로컬 실행

먼저 위의 `uv run oph compile`을 실행하세요. 웹과 Worker에는 Node.js 24와 npm을 사용합니다.

```sh
cd web
npm ci
npm run build
npx playwright install chromium
npm run test:ui
npm run preview
```

미리보기 서버가 출력한 주소에서 분야별 기준을 엽니다. 진료일을 바꾸면 위쪽 대조표와 수가표가 바뀝니다. 아래쪽 해설은 각 글에 표시된 기준일에 맞춰 작성했습니다. 원문 번호를 누르면 출처와 첨부 버전을 볼 수 있습니다.

별도 터미널을 열고 저장소 최상위 폴더에서 다음 명령을 실행하면 로컬 D1에서 API를 시험할 수 있습니다. 스키마 생성은 빈 DB에서 한 번만 실행하세요.

```sh
cd worker
npm ci
npm run typecheck
npm test
npx wrangler d1 execute DB --local --file ../build/d1-schema.sql
npx wrangler d1 execute DB --local --file ../build/d1.sql
npx wrangler dev --local
```

Worker가 출력한 주소에서 `GET /api/health`로 연결을 확인합니다. `GET /api/as-of?entity_id=disease:rvo&as_of=2026-11-05`로 기준을, `GET /api/as-of?code=C05100&as_of=2027-01-01`로 수가를 조회합니다. 읽기 전용 MCP 클라이언트는 같은 주소의 `/mcp`에 Streamable HTTP 방식으로 연결합니다. Astro 미리보기는 정적 페이지만 제공합니다. 배포 환경에서는 Pages Functions가 이 경로들을 Worker로 전달합니다.

## 검증과 산출물

`oph verify`는 출처와 권리, 유효 기간, 고시 중복과 조항 변경, 수집 상태와 쓰기 한도, 실제 사례의 회귀 여부를 검사합니다. 원본이 없는 환경에서는 합성 자료와 검증한 수치로 파서를 시험합니다. 로컬 원본이 있으면 해시와 추출 결과도 대조합니다. 한글 파일 실물 시험에는 `rhwp export-tables --json`을 지원하는 `rhwp`가 필요합니다.

`oph compile`은 `build/oph-changelog.db`(SQLite FTS5), `build/parquet/`, `build/d1-schema.sql`, `build/d1.sql`, 웹용 `build/web/reference.json`과 `build/web/fees.json`을 만듭니다. D1에는 접속하지 않습니다. 첫 빌드는 빈 DB를 가정합니다. 이후에는 마지막으로 동기화한 SQLite 사본을 `--previous 경로`로 지정하면 기본 키별로 달라진 행만 계산합니다. 표시되는 건수는 SQL이 변경할 데이터 행 수이며 실제 서비스가 집계하는 인덱스 쓰기 등은 포함하지 않습니다.

공개할 첨부파일 링크는 `uv run oph verify --recheck mohw-222-annex mohw-222-comparison`처럼 자료 ID로 확인합니다. 지정한 파일을 메모리로 내려받아 SHA-256을 대조하고, 다운로드 실패와 원문 불일치를 구분합니다. 치료재료 목록(XLSX)은 `uv run oph verify --recheck mohw-2020-252-glaucoma`처럼 실행하면 등록한 시트명·셀 주소에서 인용한 값까지 대조합니다. 기존 XLS 파일은 해시만 확인합니다. 기본 검증은 네트워크를 쓰지 않습니다.

새 해설을 쓸 때는 `content/topics/`의 머리말에 분야와 용어 식별자, 기준일을 적고 본문 문단마다 `{{rvo-2026}}`처럼 근거를 연결하세요. `content/events.yaml`은 변경 이력에 쓰는 짧은 제목입니다. 원문과 첨부파일 대신 공개 링크, SHA-256, 조항 위치를 기록합니다.

## 공개 절차

PR에서는 Python 검증과 빌드, 웹 빌드와 Worker 테스트를 실행합니다. `main`에 반영하면 같은 검증을 거친 SQLite와 Parquet 묶음을 GitHub Releases에 게시합니다. `CLOUDFLARE_API_TOKEN`과 `CLOUDFLARE_ACCOUNT_ID`가 모두 설정된 경우에만 이어서 Cloudflare에 배포합니다. 이름이 `oph-changelog`인 D1과 Pages 프로젝트가 미리 있어야 합니다.

배포 시 D1의 현재 상태를 내려받아 변경분만 계산합니다. 이때 잠시 DB 요청이 지연될 수 있습니다. 쓰기량은 각 테이블과 인덱스에 변경 행이 모두 기록된다고 가정해 보수적으로 계산합니다. 기존 D1에 적용할 때는 실제 인덱스 구성을 사용합니다. 이 추정치는 한 번의 동기화에만 적용됩니다. 스키마 작업과 당일 누적 사용량은 배포 결과에서 별도로 확인하세요. 로컬 빌드와 시험에서는 외부에 게시하지 않습니다.

## 저장소 구조

```text
oph-changelog/
├── VISION.md              # 프로젝트 목표, 원칙, 완료 검증 기준
├── AGENTS.md              # 에이전트 작업 규칙 및 Codex PR 리뷰 기준 (P0/P1)
├── data/                  # 스키마 검증 원천 데이터 (YAML / JSONL / CSV)
│   ├── ontology/          # 전 안과 정규 Entity 사전 (질환·약제·행위/DRG·기기·지표)
│   ├── events/            # PolicyEvent(1) : Official Artifact(N) 및 해시·버전
│   ├── evidence/          # 출처·인용 위치(claim_spans)가 강제된 불변 EvidenceItem
│   ├── assertions/        # 이중 시점 4층위 교차표 Assertion과 심의사례 연결
│   └── fees/              # DRG·행위·약가 정량 시계열 CSV 및 산출 가정
├── content/               # 사람 읽기용 Living Reference Markdown (YAML frontmatter)
├── src/oph_changelog/     # Python(uv) 원문 파서·검증기·DB 빌더·조회 도구
├── tests/                 # 6대 불변식(invariants) + 안과 회귀 벤치마크(recall)
├── web/                   # Astro 정적 웹 + 시각화 차트
└── worker/                # Cloudflare Workers + D1 (/mcp, /api/as-of)
```

---

## 공개 자료와 개인 메모의 경계

공개 저장소에는 법령·고시에서 추출한 기준, 출처를 밝힌 공공자료, 직접 정리한 사실과 해설을 담습니다. 재배포가 제한된 자료는 서지 정보와 수치, 원문 링크로만 제공합니다.

EyeWiki, 교과서, Zotero PDF 발췌, 기관별 오프라벨/IRB 프로토콜, 개인 임상 메모는 별도 비공개 저장소(`oph-personal`)에 `entity_ids`를 적은 Markdown 파일로 두고 로컬 환경에서만 SQLite `ATTACH`로 결합합니다. `oph-changelog`는 비공개 자료를 절대 참조하거나 포함하지 않습니다.

---

## 라이선스 및 출처 권리

- **자체 저작물(코드·온톨로지·구조화 데이터·해설·웹)**: **`MIT-No-Claude-1.0`** (MIT + No-Claude — OSI 오픈소스가 아닌 source-available 라이선스로, 일반 연구·임상·상업 이용 및 비(非)Anthropic 모델 활용은 자유로우나 Anthropic, PBC 및 Claude 모델군·크롤러·서비스의 접근·수집·학습·추론 이용을 명시적으로 배제합니다).
- **외부 공식 원천**: 각 원천의 권리(저작권법 제7조, 공공누리 제1유형 출처표시, 공공누리 제4유형·유료 저널 원문 비복제 및 링크 제공 원칙)를 준수합니다.
