---
subspecialty: oncology_trauma
topic_id: oncology-trauma
entity_ids:
  - proc:orbital_mri
  - disease:orbital_tumor
  - disease:orbital_trauma
  - disease:uveal_melanoma
  - proc:enucleation
  - disease:open_globe_injury
  - disease:retinal_detachment
  - proc:vitrectomy
  - disease:orbital_fracture
  - device:ai_proptosis_measurement
  - proc:proptosis_measurement
  - endpoint:proptosis
  - device:ai_fundus_screen
  - device:eyeart
  - device:drnoon_fundus
  - proc:fundus_photography
  - disease:diabetic_retinopathy
  - guideline:nhis_copay
  - disease:ocular_burn
  - disease:ocular_malignancy
  - guideline:uicc_tnm
  - guideline:ajcc_staging
  - disease:conjunctival_carcinoma
  - disease:conjunctival_melanoma
  - disease:lacrimal_gland_carcinoma
  - disease:retinoblastoma
  - disease:eyelid_carcinoma
  - disease:orbital_sarcoma
  - disease:ocular_adnexal_lymphoma
  - disease:posttraumatic_endophthalmitis
  - proc:open_globe_antibiotic_prophylaxis
  - endpoint:event_free_survival
  - proc:orbital_tumor_biopsy
  - device:primary_o
  - disease:orbital_rim_or_floor_defect
as_of: 2027-01-01
title_ko: 안종양 병기와 안외상 수술, 안과 AI의 적용 범위
summary_ko: 2027년 안종양 부위별 AJCC 판본과 개방성 안구손상 후 수술 시기를 살펴본다. 안과 AI는 대상 환자와 실시기관, 제품별 비급여 등재 여부를 구분한다.
---

## 안종양 병기 분류의 적용 시점

국제암연맹(UICC)은 TNM 제9판을 2026년 1월 1일부터 적용하도록 권고했다. 미국암연합위원회(AJCC)는 종양 부위에 따라 전환 시점이 다르다. 2027년 1월 1일부터 새로 진단하는 결막흑색종에는 Version 9를 적용하지만 포도막흑색종은 제8판을 유지한다. {{uicc-tnm-9}} {{ajcc-conjunctival-melanoma-2027}}

| 안종양         | 2027년 진단 시 AJCC 판본                                |
| -------------- | ------------------------------------------------------- |
| 결막암종       | Version 9로 전환 {{ajcc-conjunctival-carcinoma-2027}}   |
| 결막흑색종     | Version 9로 전환 {{ajcc-conjunctival-melanoma-2027}}    |
| 눈물샘암종     | Version 9로 전환 {{ajcc-lacrimal-gland-carcinoma-2027}} |
| 포도막흑색종   | 제8판 유지 {{ajcc-uveal-melanoma-2027}}                 |
| 망막모세포종   | 제8판 유지 {{ajcc-retinoblastoma-2027}}                 |
| 눈꺼풀암종     | 제8판 유지 {{ajcc-eyelid-carcinoma-2027}}               |
| 안와육종       | 제8판 유지 {{ajcc-orbital-sarcoma-2027}}                |
| 안부속기림프종 | 제8판 유지 {{ajcc-ocular-adnexal-lymphoma-2027}}        |

## 맥락막흑색종 치료 후 12년 생존

COMS 무작위시험에서 12년 누적 전체 사망률은 안구적출술군 41%, 요오드-125 근접방사선치료군 43%였다. 두 군의 생존 차이는 확인되지 않았다. 이 연구에 참여한 1,317명은 등록 당시 전이나 다른 암이 없었다. {{coms-28-mortality}}

## 개방성 안구손상 후 유리체절제술 시기

개방성 안구손상 환자 53명을 수상 후 4일 이내에 수술하는 군과 10~14일에 수술하는 군에 무작위로 배정했다. 6개월까지 추적한 46명 중 망막박리가 동반된 환자는 40명이었다. 첫 수술로 망막이 재유착된 환자는 조기 수술군 18명 중 15명, 지연 수술군 22명 중 7명이었다. {{ogi-vitrectomy-timing}}

두 군을 나눈 수술 시점은 연구에서 정한 기준이다. 개방성 안구손상 후 수술 시점에 관한 국내 급여기준과 심의사례는 아직 확인하지 못했다. 망막을 재유착시키기 위해 유리체절제술 중 망막하액을 배출하는 과정은 자512에 포함되어 별도 산정하지 않는다. {{ogi-vitrectomy-coverage}} {{vitrectomy-drainage}}

2027년 1월 수가파일에서 유리체 전절제술(S5121)은 12,269.40점, 부분절제술(S5122)은 2,950.36점이다. {{act-s5121-2027#act-s5121-2027-file}} {{act-s5122-2027#act-s5122-2027-file}}

## 안와종양과 외상에서 MRI를 산정할 때

두경부 MRI 기준에서 안와는 안와격막 뒤 공간을 가리킨다. 각막·결막을 제외한 안구와 눈물샘·외안근·시신경이 여기에 속한다. 안와에 생긴 림프증식성 질환은 안와종양으로 분류한다. {{orbit-mri-tumor-77}} {{orbit-mri-tumor-229}}

안와외상은 CT에서 시신경 손상이나 외안근 파열이 의심될 때 촬영 필요성을 인정한다. 이물 관련 기준은 안구나 안와에 비금속 이물이 의심되지만 단순방사선촬영이나 CT로 확인하기 어려운 경우에 한한다. {{orbit-mri-trauma-77}} {{orbit-mri-trauma-229}}

## 안와종양 생검에서 수기료를 가르는 기준

절제생검은 안와종양제거술 중 단순 수술(자523가)을 준용한다. 진단적 생검에는 표재성 기타부위 항목을 적용한다. 침생검은 나850가(3), 절개생검은 나853가(3)이다. 2017년 7월 개정에서 산정 항목은 유지하고 명칭을 정비했다. {{orbital-biopsy-excision}} {{orbital-biopsy-diagnosis}} {{act-s5231-2026}} {{act-s5231-2027#act-s5231-2027-file}} {{act-c8506-2026}} {{act-c8532-2026}}

## 안와연·안와저 결손에 쓰는 맞춤형 임플란트

커스메디의 PRIMARY-O는 환자별로 3D 프린팅해 안와연이나 안와저의 결손부를 지지하는 인공안와연이다. 국내 품목허가일은 2018년 1월 5일이다. {{device-use-2018000085}} {{permit-2018000085}}

비급여 치료재료로 등재된 날은 같은 해 4월 1일이다. 심평원 2026년 12월 목록에서도 코드 BC8002QH는 비급여다. 이 분류는 해당 임플란트에만 적용되므로 안와골절 수술료나 다른 재건 재료는 따로 확인한다. {{primary-o-initial}} {{primary-o-december}}

## 안와골절 환자의 AI 안구돌출도 측정

2026년 7월 7일부터 안와골절이 의심되거나 확진된 환자도 Glandy EXO의 평가 유예 대상에 포함됐다. 유예기간은 2027년 8월 31일까지다. 요양급여 결정을 신청한 종합병원·상급종합병원에서 안과 또는 내과 전문의가 실시할 수 있다. {{exo-fracture-145}}

급성 출혈이나 심한 안와 부종으로 돌출도가 일시적으로 달라질 수 있거나 얼굴 사진으로 안구 위치를 평가하기 어려우면 제외한다. 검사 전에 비급여 비용 등을 설명하고 서면 동의를 받아야 한다. 측정값만으로 진단이나 처치를 결정할 수 없다. 안와골절에 대한 식약처 허가 범위는 별도 확인이 필요하다. {{exo-fracture-145}} {{exo-fracture-label}}

## 안저영상 AI의 사용 조건과 비급여 목록

혁신의료기술 제40호는 녹내장이나 망막질환이 의심되는 만 19세 이상 환자의 비산동 안저영상에서 의심 부위를 찾아 진단을 돕는다. 사용기간은 2025년 12월 1일부터 2028년 11월 30일까지다. 한국보건의료연구원에 신고·접수된 기관에 안과 전문의가 근무해야 하며, 검사는 해당 기관의 의사가 실시한다. {{fundus-hta-40}}

2026년 12월 1일 비급여 목록에 추가된 제품은 DrNoon for Fundus screening이다. 유형은 기타Ⅰ, 세부코드는 007이다. 나667가는 이 제품을 적용하는 표준행위 코드다. {{fundus-drnoon-007}}

## 당뇨망막병증 선별 연구의 판독 가능률

EyeArt 2.1.0 다기관 연구에서 당뇨병 환자 893명이 검사를 마쳤다. 비산동 안저영상에서 시력을 위협하는 당뇨망막병증을 찾아내는 민감도는 95.1%, 특이도는 89.0%였다. 판독센터에서 등급을 매긴 눈 중 AI도 판독할 수 있었던 비율은 87.4%였다. 이 결과는 EyeArt의 성능을 나타내므로 국내 비급여 목록에 오른 DrNoon의 성능으로 해석할 수 없다. {{eyeart-vtdr}} {{fundus-drnoon-007}}

## 안구화상의 산정특례 등록과 재등록

눈 및 부속기 화상(T26.0~T26.4)이 기능과 일상생활에 중요한 영향을 주는지 평가한다. 이 화상으로 입원하면 V305 등록 대상이다. 중증화상 산정특례는 2026년 12월에도 해당 상병의 특례 대상 요양급여에 1년간 본인부담률 5%를 적용한다. {{copay-burn-243}}

V305는 적용 종료일부터 2년 안에 고시 별첨 3의 수술을 받아야 한 번 더 등록할 수 있다. 신청도 기존 특례 종료일부터 2년 이내이면서 수술개시일부터 1년 이내에 해야 한다. 수술개시일부터 1년간 적용한다. {{copay-burn-243}}

V306은 외래 진료 후 입원해 별첨 3의 수술을 받은 경우다. 최초 수상일부터 3년 안에 수술을 시작하고 신청까지 마쳐야 하며, 신청은 수술개시일부터 1년 이내로 제한된다. V306은 재등록할 수 없다. {{copay-burn-243}}

별첨 3은 운동제한이 있어 시행한 반흔구축성형술을 대상으로 한다. 단독 시행과 식피술 또는 국소피판술을 병행한 경우가 포함된다. V305 재등록과 V306 신규 등록 모두 수술코드를 대조한 뒤 공단 지사에 직접 신청한다. {{copay-burn-243}}

## 단안 망막모세포종에서 안구적출 후의 병리 판독

소아종양연구그룹(COG)의 전향적 연구에 등록한 소아 331명 중 321명이 중앙 병리 재판독을 받았다. 2년 무사건생존율은 병리학적 고위험 소견으로 보조항암치료가 필요했던 군에서 96%, 관찰 대상군에서 99%였다. 위험도에 따라 치료를 정했으므로 두 생존율의 차이로 항암치료의 효과를 추정할 수 없다. {{retinoblastoma-cog-pathology}}

## 개방성 안구손상 후 예방적 항생제의 투여 경로

성인 300명을 대상으로 한 무작위시험에서 급성 안내염은 정맥 세파졸린과 경구 시프로플록사신을 쓴 군에서 150명 중 3명, 세푸록심과 시프로플록사신을 모두 경구로 쓴 군에서 150명 중 4명에게 발생했다. 통계적으로 유의한 차이는 없었다(P=0.703). 고위험 소견이 있거나 이미 안내염이 확인된 환자는 연구에서 제외했다. 이 결과로 두 방법의 동등성을 단정할 수 없다. {{open-globe-endophthalmitis-prophylaxis}}
