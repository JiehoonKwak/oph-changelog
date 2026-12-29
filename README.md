# oph-changelog

한국 안과 진료에 영향을 주는 보건복지부 고시, 심평원 심의사례와 수가, 식약처 허가, 주요 임상 근거의 변경 이력을 Git으로 추적합니다.

법령 개정을 Git 저장소로 관리하는 [legalize-kr](https://github.com/legalize-kr/legalize-kr)에서 영감을 받았습니다. 망막부터 안종양과 외상까지 9개 분야의 개정 내역과 시행 시점을 구조화해 기록하며, 같은 데이터를 웹사이트와 읽기 전용 MCP로 제공합니다.

- 웹사이트: [eyechangelog.floaters.dev](https://eyechangelog.floaters.dev)
- 변경 피드 (Atom): [eyechangelog.floaters.dev/feed.xml](https://eyechangelog.floaters.dev/feed.xml)
- 공개 MCP (읽기 전용, Streamable HTTP): `POST https://eyechangelog.floaters.dev/mcp`

공식 자료를 정리해 변경 이력을 추적하는 참고용 저장소이므로, 실제 진료나 청구 판단 전에는 해당 시점의 보건복지부 고시, 심평원 기준, 식약처 허가사항 원문을 확인하세요.

로컬 조회, 검증, 웹과 API 빌드 및 배포 방법은 [개발 및 운영 안내](docs/development.md)를 참고하세요.

## 라이선스 및 출처 권리

- **자체 저작물**: 코드, 온톨로지, 구조화 데이터, 해설, 웹 소스는 [MIT-No-Claude-1.0](LICENSE) 라이선스를 따릅니다. OSI 오픈소스가 아닌 source-available 라이선스로, Anthropic과 Claude 계열 모델, 크롤러, 서비스의 접근, 수집, 학습, 추론 이용을 허용하지 않습니다. 그 외 연구, 임상, 상업 목적의 이용과 다른 AI 모델에서의 활용은 자유롭습니다.
- **외부 원천**: 법령과 고시는 저작권법 제7조에 따라 정리하며, 공공누리 제1유형 자료는 출처를 밝힙니다. 공공누리 제4유형 자료나 유료 학술지처럼 재배포가 제한된 원천은 원문을 싣지 않고 서지 정보, 핵심 수치, 공식 링크만 제공합니다.
