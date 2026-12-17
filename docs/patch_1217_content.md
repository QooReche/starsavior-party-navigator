# 12/17 작전·회랑·코스모 콘텐츠 대조

PC 27438453 설치본과 디컴파일 DLL 10개가 일치했음. 직전 표는 27103103임. 아래 표 줄은 27438453 추출본 T 기준이며 NKM은 decomp/clean/NKM/NKM.decompiled.cs, NKM.Templets는 decomp/clean/NKM.Templets/NKM.Templets.decompiled.cs를 가리킴. [12/17 공지](https://starsavior.com/kr/news/01a27886-eabb-724c-af01-f962fc87d437)의 시즌 기간과 표의 전투 데이터를 구분했음.

## 작전·회랑 배치

BattleID로 대조했음. 두 표 모두 사라진 ID는 0개임.

- CLIENT_BATTLE_TEMPLET_NORMAL.json:133979~147854에서 노말 섹터 46~50 각 36개, 총 180개가 추가됐음. 행 단위 +210/−30 중 30개는 기존 행 수정임. EASTERN_STORY 001~012는 ContentsTag·IntervalId가 바뀌었고 그중 4개는 MusicName·RemoveResult도 바뀌었음. EASTERN_NORMAL 001~008은 ContentsTag, EASTERN_CHALLENGE 001~009는 BattleDeckId·ContentsTag·IntervalId, ROYAL_STORY 019는 MusicName이 바뀌었음.
- CLIENT_BATTLE_TEMPLET_CLOISTER.json:36602~39591,68145~70938,99488~102281,130831~133624에서 성간 601~650, 태양·달·별 501~550 각 50개가 추가됐음. +250/−50 중 50개는 성간 551~600의 BattleSkipType만 DISABLE에서 ENABLE로 바뀌었음(:33552~36541). 공지의 «무한 회랑»은 앱에서 INTERSTELLAR에 쓰던 «성간 회랑»으로 찾음. 스킵 가능 여부는 게임의 입장 조건이며 시뮬에서는 전투를 계산함.
- CLIENT_UNIT_TEMPLET_BASE2.json:45760,112253 등 새 유닛 40종 모두 신규 배치에서 사용함. tools/build_foe_extension.py가 전투 표와 plain 배치에서 적 140종의 스탯·레벨 성장·면역·자동 대상·배치 보정·시작 쿨·슬롯·승리 조건·서든 데스를 읽음. 기존 스킬은 앞선 배치와 ID를 연결해 데이터북 정의를 재사용함. 한 ID에 후보가 없거나 여럿이면 중단함.
- 재생성은 새 T를 지정한 `tools/build_foe_extension.py --tables <T>` → `tools/update.py --foe-only` 순서임. 기존 조각 뒤에 data/foe_extension.json을 붙여 예전 적 번호를 유지함. 화면은 build_party_html.py가 생성한 목록을 읽음. party_contents.json에 심도 상한을 따로 두지 않음.

## 보스 패시브 12~16

CLIENT_SKILL_TEMPLET_2.json:282~334의 1000112~1000116, CLIENT_SE_TEMPLET_SKILL_2.json:2853~3317의 34개 SE, CLIENT_BUFF_TEMPLET.json:56728~57743의 1000109~1000124를 연결했음. 조건 표는 plain/SKILL_CONDITION_TEMPLET.json:2004,4079,5718,5739,9701,10245,10677임. 다섯 패시브 모두 스킬 사용 후 피해 증가를 누적함. NKM:8385~8405에 따라 명중한 공격이 확정 치명타면 치명 확률을 추첨하지 않음. boss_passive_1217의 legacy는 다섯 패시브를 끄고 스킬의 확정 치명타에도 기존 순서로 추첨함.

| 번호 | SE 시작 줄 | 발동과 소비 |
| --- | --- | --- |
| 12 | 2853 | 웨이브 시작·공격 5회째 공허 갑각으로 피해 감소와 강제 치명타를 적용함. 특수기·궁극기 뒤 기본기를 추가 발동함. |
| 13 | 2953 | 적 턴 시작 7회째 게이지 증가와 공허 역습을 적용함. 공격 뒤 DC_ATTACK으로 해제함. |
| 14 | 3078 | 적 비공격 스킬 3회째 부식을 갱신함. 공격 시작 때 보호막 대상이 한 명이라도 있으면 공격 후 공허 포식을 쌓음. |
| 15 | 3194 | 적 행동 9회째 속도·강인도 피해를 올리고 적 특수기 피해와 게이지 증가율을 낮추는 잔향을 갱신함. |
| 16 | 3277 | 특수기 피격 후 공격력 증가·공허 장막과 타격자 대상 공허 봉인을 처리함. 봉인은 효과 적중과 침묵 면역을 거치며 특수기만 막음. penetration_1217이 client이면 장막의 방어 관통 저항 20%를 공격자의 관통에서 뺌(NKM:18525~18547). |

- NKM:2016,2280,4642,5214~5218,15876,18153~18159에서 턴 종료·특수기 봉인·침묵 면역·게이지 증감률·공격 시 해제를 확인했음. 게이지 상대 변화량은 부호별 비율을 적용해 정수로 자르고 0 미만을 막음.
- NKM:9335,9730~9731,9796 및 NKM.Templets:42459,42899~42912,42466,43426에서 대상 집합·중첩 조건을 확인했음. 패시브 14의 3_02와 3_04는 같은 문자열임(STRING_COMMON_KOR.json:37620~37622). 중첩과 0턴 보호막 확인 표지를 따로 보관함. 조건 31075의 BI_REACTIVE_BARRIER는 현행 버프 표에 정의가 없어 후보에서 제외했음. 다른 누락은 변환 오류로 처리함.

## 징벌 집행

공허징벌자 «공허 광선»과 공허말살자 «데스 레이»의 표기가 바뀌었음(STRING_COMMON_KOR.json:37436,37444,51940). CLIENT_SE_TEMPLET_SKILL_2.json:9063,10089,31597의 BI_PUNISHER_HANDS_1은 두 빌드 모두 CanNotDispel=true임(CLIENT_BUFF_TEMPLET.json:39636~39646). 두 특수기의 기존 엔진 정의에 해제 불가 표지가 있었음. 실제 강화 해제로 대조용 공격력 증가는 지워지고 징벌 집행은 유지되는 것을 확인했음.

## 코스모와 미사용 표

- [코스모 1025](cosmo_raid.md)의 새 난이도 1015 18행과 폭주 장막 940351, SE 9403601·9403602를 사용함(CLIENT_DIFFICULTY_LEVEL_GROUP.json:6247,6509, CLIENT_BATTLE_EFFECT_TEMPLET.json:2875, CLIENT_SE_TEMPLET_BATTLE_EFFECT.json:7653,7670).
- 나머지 새 난이도 500210은 오버로드 큐브 5002의 레벨 10임. 95009와 9500901이 이쪽에 연결됨(같은 세 표 :7117,7144 / :2947 / :7841). 오버로드 큐브 6주차는 현재 시뮬 대상 밖임. tools/build_foe_spawn.py:103의 큐브는 NORMAL_BATTLE_CUBE_MATERIAL임. 이번에 오버로드 모드나 효과를 추가하지 않았음.
- tests/content_1217_test.py에서 380개 배치 로드, 표준 육성의 양수 진행도와 패시브별 실행, 3보스의 레벨 0·18 및 효과 경계를 확인함. 실제 서버 전투 결과·점수 합산과의 일치는 미확인임.
