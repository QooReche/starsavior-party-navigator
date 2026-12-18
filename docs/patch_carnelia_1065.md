# 카넬리아 · 나이트폴 이브 1065

2026-12-17 PC 빌드 27438453에서 구원자·아르카나 공개를 확인했음. [패치 대조](patch_1217.md)에 두 빌드의 차이와 공통 피해식 변경을 정리했음.

## 반영 범위

- `carnelia-moon-striker` / 1065 / `NKM_UNIT_S_DRESS_LANTERN`을 클라 직행 로스터에 추가했음. 달·스트라이커·정신 공격이며 한국어 문자열의 부제는 **나이트폴 이브**임.
- 기존 `carnelia` / 1005 / 방랑자·캐스터와 키·ID·스킬·표시 이름을 분리했음. 카테고리 1005는 공유함. 코스모 시즌 1024 보스 `carnelia`는 보스 등록과 배치 ID로 별도 처리됨.
- 레벨별 스킬 SE·계수·쿨타임, 돌파 패시브, 성장·공명·별 등급, 노바 버스트를 클라 표에서 생성했음. 모든 신규 실행 SE를 지원하며 `sim=false`나 근사 효과를 넣지 않았음.
- 추천은 `DB 미반영`이었고 슬롯이 비어 있었음 → 12/18부터 가이드 사이트의 기본 구성(여정 저장소 12/17 갱신본)을 임시로 채움. 가이드의 `savior-detail-assets/1065-portrait.webp`가 조사 시 HTTP 404라 그림 없음으로 처리했음. 임의 이미지는 없음.
- `T/CLIENT_BANNER_TEMPLET.json:1231–1243,1246–1258`에서 MAIN_OPEN과 DATE_OBSERVE_PICK_UP_S_DRESS_LANTERN의 구원자·아르카나 연결을 확인해 `PENDING_CLIENT_IDS = set()`으로 전환했음.

## 클라 근거

빌드 27438453 추출본 기준임. 아래 표는 `T/CLIENT_` 접두사를 생략했음. 코드는 `decomp/clean/` 기준임. 설치본과 디컴파일 DLL 10개가 일치했음.

| 항목 | 반영 내용 | 파일:줄 |
|---|---|---|
| 식별 | 1065·카테고리 1005·달·스트라이커·정신·부제·스킬 목록 | `UNIT_TEMPLET_BASE1.json:2576`, `:2615` |
| 스킬 | 달의 전령 / 여로에 오르리 / 여명과 함께 춤을 / 페르마타 | `SKILL_TEMPLET_1.json:3100`–3150 |
| 계수 | 기본·특수·궁극기 계수와 레벨별 보정을 적용함. 궁극기 공격력 140%→190% | `DAMAGE_TEMPLET.json:563`, `:567`, `:571` |
| 특수기 | 멜로디 3중첩·행동 게이지 30%, 6레벨부터 쿨 6→5 | `SE_TEMPLET_SKILL_1.json:43470`, `:43485`; `SKILL_LEVEL_GROUP_TEMPLET_1.json`의 1065 특수기 그룹 |
| 궁극기 | 냉각 1중첩·녹턴 부여 | `SE_TEMPLET_SKILL_1.json:43660`, `:43674` |
| 녹턴 | 치명타 피해 30%, 다음 공격 후 제거 | `BUFF_TEMPLET.json:31470`의 `DC_ATTACK`; 기존 해제 경로 사용 |
| 패시브 해금 | 돌파 1에서 고유 패시브 해금, 미습득 레벨 0은 비활성 | `LIMIT_BREAK_TEMPLET.json:1108` |
| 패시브 시작 | 전투 시작 시 궁극기 쿨을 최대 8턴으로 강제 설정 | `SE_TEMPLET_SKILL_1.json:43868`; `BUFF_TEMPLET.json:8412`, `:8427`; `NKM/NKM.decompiled.cs:3136`–3152 |
| 냉각 보정 | 패시브 레벨별 중첩당 치명타 피해 3/3/6/9%, 냉각 최대 5; 상시 공격력 0/5/10/15% | `SE_TEMPLET_SKILL_1.json:43883`–43967; `SKILL_LEVEL_GROUP_TEMPLET_1.json:33242` 이후 |
| 멜로디 획득 | 자신 포함 아군 공격 궁극기 후 +1, 단일 적 대상이면 추가 +1; 실제 타격 기록 필요 | `SE_TEMPLET_SKILL_1.json:43988`, `:44003`; `NKM/NKM.decompiled.cs:10907`–10999, `:9571`–9603 |
| 단일 적 판정 | `NSTT_ENEMY_ONE`와 `NSTT_REACT_ENEMY_TARGET`만 해당; 타격 수로 추정하지 않음 | `NKM.Templets/NKM.Templets.decompiled.cs:33164`–33171, `:43187`–43194 |
| 멜로디 소비 | 최대 10, 자신 턴 시작에 5 이상이면 궁극기 쿨 초기화 후 정확히 5 소비 | `BUFF_TEMPLET.json:31409`; `SE_TEMPLET_SKILL_1.json:44018`, `:44034` |
| 성장·공명 | SSR 스트라이커 성장 템플릿·1065 공명·돌파 표 | `UNIT_STAT_TEMPLET1.json:51`; `RESONANCE_TEMPLET.json:16608`; `LIMIT_BREAK_TEMPLET.json:1108` 이후 |
| 노바 | 즉시 피해 증가 15%, 각 공격 강인도 고정 피해 +1, 궁극기 방어 관통 20% | `NOVA_BURST_TEMPLET.json:655`; `SE_TEMPLET_NOVA_BURST.json:885–900` |
| 고유 잠재력 | 11065는 카테고리 1005, 치명타 확률 +10%, 다른 아군 궁극기 후 삶의 감각(최대 5) | `SE_POTENTIAL_TEMPLET.json:236`, `:242`; `POTENTIAL_LEVEL_GROUP_TEMPLET.json:151`; `SE_TEMPLET_POTEN.json:742`, 조건 8403 |

`carnelia_1065` 규칙은 새 조건 판정과 쿨타임 증가량 0의 최대값 설정을 켬. `value=true`, `legacy=false`, 근거를 `battlesim/rules/default.json`에 기록했음. 기존 해시 시험은 legacy 값을 명시하며 기대 해시를 바꾸지 않았음. 신규 회귀 시험은 규칙 true·false 양쪽에서 기존 결과가 같은지 검사함.

## 여명의 무도와 습득 잠재력

- `CLIENT_ARCANA_TEMPLET.json:1040–1060`의 7106501은 카테고리 1005, 체력, 구원자 전용임. 이름은 `STRING_COMMON_KOR.json:103598–103600`에서 확인했음. 기존 7100501 «꽃들에게 죽음을»은 별도 보상 목록을 유지함.
- `CLIENT_ARCANA_EVENT_GROUP_TEMPLET.json:867–883`의 세 이벤트 중 710650103 → `CLIENT_JOURNEY_EVENT_TEMPLET.json:18039–18046` 성공 보상 110650 → `CLIENT_JOURNEY_REWARD_TEMPLET.json:6425–6427` RT_SE_POTEN 11065 «삶의 감각»으로 연결됨. 전투에서는 두 카넬리아 각각의 내 정보에 습득 ID가 있을 때만 적용함.
- `CLIENT_ARCANA_UNIQUE_PROMOTE_TEMPLET.json:308–312`와 `CLIENT_ARCANA_PROMOTE_TEMPLET.json:6340–6346`의 «여명의 고동»은 여정 체력 훈련 보너스임. `data/myinfo_combat.json`의 `arcana_unique`에 여정 효과로 분류했음.
- `plain/SKILL_CONDITION_TEMPLET.json:9635–9642` 조건 52210은 녹턴 보유 시 기본기 조건임. 실행 SE·스킬·UnitScript에서 참조하지 않아 특수기 추가 시전을 넣지 않았음.

## 검증

두 이격의 동시 편성·스킬·표시 이름·공유·습득 잠재력 분리, 달 회랑 100의 실제 시전·패시브·잠재력 발동, 시작 쿨·멜로디 소비·냉각·녹턴·노바를 검사했음. 준비 시점의 기존 편성 결과 해시는 보존했음. 이번 빌드의 추가 검증과 미확인 항목은 [12/17 기록](patch_1217.md)에 있음.
