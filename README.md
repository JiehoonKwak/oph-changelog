# oph-changelog

한국 안과 임상의가 진료일에 맞춰 임상 근거, 식약처 허가, 건강보험 급여 기준과 심의사례, 실제 진료 관행을 대조할 수 있도록 만든 공개 기준서입니다.

현재는 9개 세부전공의 용어 사전과 애플리버셉트·히알루론산 점안제·백내장 포괄수가 관련 사례를 로컬에서 조회할 수 있습니다. 전 분야의 기준서 본문, 웹 화면과 공개 API는 준비 중입니다. 조회 결과가 비어 있으면 해당 시점의 자료가 수록됐는지 먼저 확인하세요. 빈 결과만으로 비급여라고 판단할 수 없습니다.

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
uv run oph query --as-of 2026-11-05 --entity drug:aflibercept_2mg --indication disease:rvo
uv run oph query --as-of 2027-01-01 --code C05100 --facility 의원
```

- **진료일과 공개일**을 구분합니다. `--as-of`는 진료일입니다. 종료일 당일도 유효 기간에 포함합니다. 기본 조회에서는 이후 공개된 심의사례도 함께 보여 줍니다. 예를 들어 `--as-of 2022-08-19 --indication disease:dme`에 `--known-at 2024-08-29`를 더하면 이튿날 공개된 불인정 사례는 표시되지 않습니다. 이력은 수록한 고시와 첨부본을 기준으로 복원합니다.
- **근거와 적용 범위**는 각 결과의 `evidence`에서 확인할 수 있습니다. 고시 번호, 조항 위치, 원문 링크와 SHA-256을 함께 제공합니다. `unverified_gap`은 해당 조건의 근거를 확인하지 못했다는 뜻입니다. `institution_specific`은 특정 기관의 사례입니다. 개별 약제의 등재 이력만으로 특정 적응증의 급여 여부를 판단하지 않습니다.
- **수가**는 심평원 일자별 수가표의 C05100·C05101을 수록했습니다. 기본값은 입원 1일, 기본 시간대, 본인부담 20% 표입니다. `--stay-days`, `--modifier 야간공휴`, `--copay`로 바꿀 수 있습니다. 총액과 보험자·본인부담액은 각각 원표에서 읽습니다. 기준점수와 환산지수의 곱은 비교용이며 실제 청구액이나 순이익을 뜻하지 않습니다.
- **개인 메모**는 외부 폴더의 Markdown 파일 맨 위에 `---`로 감싼 YAML 한 줄(예: `entity_id: drug:aflibercept_2mg`)을 넣어 연결합니다. `uv run oph personal-query --personal-dir ~/my-notes --as-of 2026-11-05 --entity drug:aflibercept_2mg`로 조회하면 공개 DB는 읽기 전용으로 열리고 메모 색인은 메모리에서만 유지됩니다. 출력에 메모 본문이 포함되므로 공유에 주의하세요.

## 검증과 산출물

`oph verify`는 출처와 권리, 유효 기간, 고시 중복과 조항 변경, 수집 상태와 쓰기 한도, 실제 사례의 회귀 여부를 검사합니다. 원본이 없는 환경에서는 합성 자료와 검증한 수치로 파서를 시험합니다. 로컬 원본이 있으면 해시와 추출 결과도 대조합니다. 한글 파일 실물 시험에는 `rhwp export-tables --json`을 지원하는 `rhwp`가 필요합니다.

`oph compile`은 `build/oph-changelog.db`(SQLite FTS5), `build/parquet/`, `build/d1-schema.sql`, `build/d1.sql`을 만듭니다. D1에는 접속하지 않습니다. 첫 빌드는 빈 DB를 가정합니다. 이후에는 마지막으로 동기화한 SQLite 사본을 `--previous 경로`로 지정하면 기본 키별로 달라진 행만 계산합니다. 표시되는 건수는 SQL이 변경할 데이터 행 수이며 실제 서비스가 집계하는 인덱스 쓰기 등은 포함하지 않습니다.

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

## 공개 vs 개인 오버레이 분리

공개 저장소에는 법령·고시에서 추출한 기준, 출처를 밝힌 공공자료, 직접 정리한 사실과 해설을 담습니다. 재배포가 제한된 자료는 서지 정보와 수치, 원문 링크로만 제공합니다.

EyeWiki, 교과서, Zotero PDF 발췌, 기관별 오프라벨/IRB 프로토콜, 개인 임상 메모는 별도 비공개 저장소(`oph-personal`)에 순수 Markdown(+동일 `entity_id` frontmatter)으로 두고 로컬 환경에서만 SQLite `ATTACH`로 결합합니다. `oph-changelog`는 비공개 자료를 절대 참조하거나 포함하지 않습니다.

---

## 라이선스 및 출처 권리

- **자체 저작물(코드·온톨로지·구조화 데이터·해설·웹)**: **`MITNC-1.1`** (`the-shop/mitnc`, MIT + No Capture — 일반 상업 이용·포크는 자유로우나 비대칭 연구 제한·VIP 게이팅을 행하는 Excluded Party의 수집·학습·이용을 배제합니다).
- **외부 공식 원천**: 각 원천의 권리(저작권법 제7조, 공공누리 제1유형 출처표시, 공공누리 제4유형·유료 저널 원문 비복제 및 링크 제공 원칙)를 준수합니다.
