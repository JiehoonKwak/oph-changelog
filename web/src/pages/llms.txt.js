import { topics, workflows, workflowLink } from "../data.js";
export const GET = () =>
  new Response(
    [
      "# 안과 기준서",
      "> 진료일별 급여 기준과 심의사례. 미확인은 비급여 판정이 아닙니다. 인용할 때 원문 링크, 시행일과 상태를 함께 표시하세요.",
      "## 기준서",
      ...topics.map(
        (t) => "- [" + t.title_ko + "](/topics/" + t.topic_id + "/)",
      ),
      ...(workflows.length
        ? [
            "## 실무 기준",
            ...workflows.map(
              (w) => "- [" + w.title_ko + "](" + workflowLink(w) + ")",
            ),
          ]
        : []),
      "## 데이터",
      "- [고임팩트 변경 피드 (Atom)](/feed.xml)",
      "- [공개 기록](/data/reference.json)",
      "- [포괄수가 비교](/data/fees.json)",
      "- [출처와 이용 조건](/sources/)",
      "- [MCP](/mcp) POST, Streamable HTTP",
      "- [시점 조회](/api/as-of?entity_id=disease:rvo&as_of=" +
        topics[0].as_of +
        ")",
      ...(process.env.GITHUB_REPOSITORY
        ? ["oph-changelog.db", "parquet.tar.gz"].map(
            (f) =>
              "- [" +
              f +
              "](https://github.com/" +
              process.env.GITHUB_REPOSITORY +
              "/releases/latest/download/" +
              f +
              ")",
          )
        : [
            "- GitHub Releases (공개 후 제공): oph-changelog.db (SQLite), parquet.tar.gz (Parquet)",
          ]),
      "",
    ].join("\n"),
  );
