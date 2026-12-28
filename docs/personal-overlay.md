# 공개 기준과 개인 메모를 함께 조회하는 방법

개인 메모는 공개 프로젝트 밖에 둡니다. 예를 들어 홈 디렉터리 아래 별도 비공개 저장소를 만들고 `oph-personal` 용도로 쓸 수 있습니다. 예시에서는 폴더 이름을 `eye-notes`로 정했습니다. 원격 저장소나 동기화 서비스는 필요하지 않습니다.

## 메모 작성

공개 프로젝트의 최상위 폴더에서 다음 명령으로 로컬 저장소와 예시 파일을 만듭니다. 이미 메모가 있다면 새 폴더를 만들 필요 없이 기존 폴더를 사용하세요.

```sh
notes="$HOME/eye-notes"
git init -b main "$notes"
if [ ! -e "$notes/rvo.md" ]; then
  cat > "$notes/rvo.md" <<'MARKDOWN'
---
entity_ids:
  - disease:rvo
  - drug:aflibercept_2mg
---
## 확인할 항목

반대 눈 시력과 발병 시점을 함께 확인하기.
MARKDOWN
fi
```

이미 `$notes/rvo.md`가 있으면 기존 메모를 덮어쓰지 않고 그대로 유지합니다.

식별자는 공개 프로젝트의 [용어 사전](../data/ontology/entities.jsonl)에서 복사하세요. 같은 약제라도 용량별로 식별자가 다를 수 있습니다. 한 항목에만 연결할 때는 기존 형식인 `entity_id: disease:rvo`도 쓸 수 있습니다. 두 형식을 한 파일에 섞거나 등록되지 않은 식별자를 쓰면 조회를 중단합니다. 머리말이 없는 파일은 건너뜁니다.

## 로컬 조회

```sh
uv run oph compile
uv run oph personal-query --personal-dir "$notes" --as-of 2026-11-05 --entity disease:rvo
uv run oph verify
```

결과의 `assertions`에는 공개 기준이, `notes`에는 해당 식별자의 메모가 나옵니다. 진료일과 자료 공개일은 공개 기준에만 적용됩니다. 개인 메모에는 날짜 필터가 없습니다.

명령을 실행할 때만 SQLite가 공개 DB를 읽기 전용으로 연결합니다(`ATTACH DATABASE`). 메모 색인은 메모리에서 만들며 명령이 끝나면 사라집니다. 공개 DB와 웹, D1에는 메모를 쓰지 않습니다. `oph verify`는 공개 DB가 컴파일 직후와 같은지 검사합니다.

출력에는 메모 본문과 파일 이름이 들어갑니다. 이 출력을 공개 이슈나 빌드 로그에 붙여 넣지 마세요. 예시처럼 환자를 식별할 수 있는 정보 없이 작성하세요.
