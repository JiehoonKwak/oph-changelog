# oph-changelog

한국 안과 전문의와 임상의를 위한 공개·오픈소스 **안과 임상 기준서(Living Reference) 및 변경로그(Changelog)** 저장소입니다.

국내 안과 진료와 청구 현장에서 가장 큰 마찰이 생기는 네 층위—**임상 근거(핵심 RCT·가이드라인) ↔ 식약처 허가(MFDS) ↔ 심평원 급여·공개심의사례·수가(MOHW/HIRA) ↔ 실제 현장 관행**—를 단일 정규 데이터 모델과 시간축(시행일·발령일 이중 시점)으로 연결합니다.

> **안내**: 본 저장소와 웹사이트는 공식 원문을 구조화·대조한 참고 자료입니다. 실제 진료 및 요양급여 청구 판단은 반드시 시술·진료 시점의 보건복지부 고시 원문, 심평원 기준, 식약처 허가사항을 최종 확인하세요.

---

## 무엇이 다른가

- **전 안과 9개 세부전공 기준서 + 변경로그**: 망막·유리체, 백내장·굴절, 녹내장, 각막·외안부, 소아·사시, 안성형·안와, 신경안과, 포도막, 안종양·외상 전체를 다룹니다.
- **이중 시점(`as-of date`) 버전 관리**: `예고일 → 의결일 → 발령일(관측시점) → 시행일(유효시점) → 정정일`을 분리해, “특정 진료일 당시 유효했던 기준”을 정확히 복원합니다.
- **조항 단위 Diff & 첨부파일 완결 파싱**: 동일 고시번호의 수정 첨부(`수정2`)와 후속 운영자료(예: 포괄수가 일자별 수가 ZIP)를 하나의 `PolicyEvent`로 병합하고, 실제 개정 조항(`substantive_change`)과 기존 유지 조항(`carry_forward`)을 구분합니다.
- **수치 기준 + 공개심의사례 분리 연결**: 수치 컷오프(예: 중심망막두께 300μm)만 보고 급여 가능을 단정하지 않고, 황반 위축 등으로 불인정된 심평원 공개심의사례를 당시 규칙 버전에 연결해 실제 삭감 함정을 함께 보여줍니다.
- **사람용 웹 + AI용 구조화 출력의 단일 원천**:
  - **웹 (Cloudflare Pages)**: 4층위 교차표, 수가·약가 시계열 그래프, 시점 비교, 조항 Diff
  - **분석용 데이터 (GitHub Releases)**: 검증 완료된 `SQLite (FTS5)` 및 `Parquet / KGX JSONL`
  - **실시간 AI 인터페이스 (Cloudflare Workers + D1)**: 공개 `/mcp` 엔드포인트 및 `as-of` 질의 API

---

## 저장소 구조

```text
oph-changelog/
├── VISION.md              # 프로젝트 목표, 원칙, 완료 검증 기준
├── AGENTS.md              # 에이전트 작업 규칙 및 Codex PR 리뷰 기준 (P0/P1)
├── data/                  # 스키마 검증 원천 데이터 (YAML / JSONL / CSV)
│   ├── ontology/          # 전 안과 정규 Entity 사전 (질환·약제·행위/DRG·기기·지표)
│   ├── events/            # PolicyEvent(1) : Official Artifact(N) 및 해시·버전
│   ├── evidence/          # 출처·인용 위치(claim_spans)가 강제된 불변 EvidenceItem
│   ├── assertions/        # 이중 시점 4층위 교차표 Assertion 및 간극 플래그
│   └── fees/              # DRG·행위·약가 정량 시계열 CSV 및 산출 가정
├── content/               # 사람 읽기용 Living Reference Markdown (YAML frontmatter)
├── src/oph_changelog/     # Python(uv) 수집·파싱(rhwp/openpyxl/pypdf)·검증·DB 빌더
├── tests/                 # 6대 불변식(invariants) + 안과 회귀 벤치마크(recall)
├── web/                   # Astro 정적 웹 + 시각화 차트
└── worker/                # Cloudflare Workers + D1 (/mcp, /api/as-of)
```

---

## 공개 vs 개인 오버레이 분리

본 공개 저장소(`oph-changelog`)는 저작권법 제7조 비보호 법령·고시, 공공누리 제1유형(출처표시), 오픈 임상근거(PubMed/Europe PMC, ClinicalTrials.gov, OpenAlex, openFDA, EMA) 및 자체 구조화 저작물만 포함합니다.

EyeWiki, 교과서, Zotero PDF 발췌, 기관별 오프라벨/IRB 프로토콜, 개인 임상 메모는 별도 비공개 저장소(`oph-personal`)에 순수 Markdown(+동일 `entity_id` frontmatter)으로 두고 로컬 환경에서만 SQLite `ATTACH`로 결합합니다. `oph-changelog`는 비공개 자료를 절대 참조하거나 포함하지 않습니다.

---

## 라이선스 및 출처 권리

- **자체 저작물(코드·온톨로지·구조화 데이터·해설·웹)**: **`MITNC-1.1`** (`the-shop/mitnc`, MIT + No Capture — 일반 상업 이용·포크는 자유로우나 비대칭 연구 제한·VIP 게이팅을 행하는 Excluded Party의 수집·학습·이용을 배제합니다).
- **외부 공식 원천**: 각 원천의 권리(저작권법 제7조, 공공누리 제1유형 출처표시, 공공누리 제4유형·유료 저널 원문 비복제 및 링크 제공 원칙)를 준수합니다.
