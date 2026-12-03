# 12/03 기존 콘텐츠 후속 대조

기준: PC 27103103. `check_build.py`에서 설치본과 디컴파일 DLL 10개 일치했음. 클라 경로는 비공개 static-data 기준임. 코스모 파일은 조사만 했음.

## 일반 적 면역

- `build_foe_immunity.py`가 배치·역할·속성으로 연결한 적 변형 4,395개를 대조했음. ImmuneInfoId→ImmuneGroupId→BuffId→한국어 효과명을 연결하고, 여러 클라 후보의 면역이 다르면 실패함.
- 차이는 성간 회랑 FLOOR 485, 태양·달·별 회랑 FLOOR 435의 공허절멸자 4곳뿐이었음. 스킬/특수기/궁극기 쿨타임 증가를 기존 엔진의 묶음 이름 «스킬 쿨타임 증가»로 연결했음.
- `data/foe_immunity.json`에 차이가 있는 변형만 저장함. 이름·기본 능력치·스킬 이름·배치 변형을 확인한 뒤 `build_foe.py`와 `FoeDef`가 같은 함수를 사용함. 인덱스 변경으로 다른 적에 붙지 않게 했음. `STARSAVIOR_STATIC`을 지정한 `update.py`가 대조부터 재생성함.
- 근거: `tables/UNIT_TEMPLET_BASE2.json` 유닛 95671·95677, `tables/IMMUNE_GROUP_TEMPLET.json:8`(1001, 쿨타임 목록 33~37), `decompiled/Star.Templets/Star.Templets.decompiled.cs:11270`(ImmuneInfo 로드), `:11278`(그룹 연결), `:34342`(유닛 연결).

## 자동 표·UnitScript

static-data `2b102b7^..2b102b7`을 주석 제거 후 행 단위로 비교했음.

- `Plain/AUTO_SKILL_TEMPLET.json`: 25 추가. 헤이즐 고유 스택 5에서만 사용함.
- `Plain/AUTO_SKILL_TARGET_TEMPLET.json`: 기존 42·1009의 보호막/비보호막 목록에 미니건 보스·코스모 밤의 절망 버프 추가. 1036(밤의 절망 격파 확인), 30061(헤이즐 받는 출혈 피해 증가 미보유) 추가.
- `Plain/SKILL_CONDITION_TEMPLET.json`: 35행 추가, 1163·8200·39026 삭제. 기존 보호막 조건 목록 확장, 80은 일반 보호막 한 종류에서 전체 목록으로 확장. 1162는 «내 턴·추가 발동·단일 대상»에서 «기본기·추가 발동»으로 변경(`:1055`). 신규 레이시·헤이즐·밤의 절망 조건 등이 추가됨.
- `UnitScript/JSON_UT_NKM_UNIT_BASE_SAVIOR.json:26`: 로비 쓰다듬기 애니메이션 `UI_TOUCH`→`UI_STROKE`. 전투 로직 변경이 아님.
- `build_auto_skill.py`·`build_foe_auto.py`·`build_foe_react.py`·`build_myinfo_combat.py` 재실행 결과, 네 산출물 모두 시작 HEAD와 같았음. 레이시 병합에서 이미 생성한 내용이며 미공개 구원자 규칙은 현재 로스터에 추가하지 않았음.

## 코스모 SET_15 — 확인만

- 조사 시점 `data/cosmo_raid.json`은 시즌 1023, 1024 보관 파일은 없었음. `tools/build_cosmo_raid.py:47`의 EFFECT_KIND에 15가 없고 엔진에도 해당 노바 감소 처리 등록이 없었음. 따라서 1024의 새 대상 지정이 사용된다고 볼 수 없음.
- 클라 `tables/SE_TEMPLET_BATTLE_EFFECT.json:7127`의 9401501은 `NSETT_AUTO_ENEMY_ONE`, AutoTargetId 4임. 별도 코스모 작업에서 시즌 생성과 SET_15의 대상 선택·노바 감소 실행을 함께 확인해야 함. 코스모 파일은 수정하지 않았음.

## 언어별 문자열

- 공용 `tools.tables.jsonc`가 옛 `hard/STRING_COMMON.json` 요청을 현재 `STRING_COMMON_KOR.json`(추출 루트 또는 hard)로 연결함. 새 파일과 낡은 단일 파일이 함께 있으면 새 한국어 파일을 우선함. 단일 파일만 있는 옛 추출본도 지원함.
- `build_buff_flags.py --tables`를 실제 27103103 추출본으로 실행했고 `--static` 출력과 내용이 같았음. 같은 로더를 쓰는 `build_hit_stats.py`·`build_foe_cosmo.py`·`build_cosmo_raid.py`도 이 경로를 사용함. `ClientTables` 초기화까지 실행했으며 코스모 시즌 빌드는 실행하지 않았음.
- `client_view.py`는 언어별 ko/en·Keys 별칭을 보존하고 ImmuneInfo/Group/EffectGroup 및 조건 표도 전달함.

## 레이시 공용 카테고리

- 유닛 1049·1064는 카테고리 1049. 리디아 1034·1060은 1034, 세레스 1033·1059는 1033을 공유함. 표 근거: `tables/UNIT_TEMPLET_BASE1.json:1393,1445,1904,2370,2421,2527` 각 행의 CharacterCategoryNum.
- 아르카나 7106401도 카테고리 1049(`tables/ARCANA_TEMPLET.json:1016`). 클라 아르카나 선택은 카테고리 중복을 `SameArcana`·`SameSavior`로 거부함(`decompiled/NKC/NKC.decompiled.cs:219188,219192`). 여정 지원 자동 편성도 구원자 카테고리를 제외하고 아르카나를 카테고리로 묶음(`:187414~187418`). «전용»을 1064에게 자동 장착한다는 뜻으로 해석하면 안 됨.
- 잠재력 11064는 PLR_UNIT·PTC_UNIQUE·카테고리 1049(`tables/SE_POTENTIAL_TEMPLET.json:217`). 클라 적합성은 유닛 카테고리를 전달하고 PLR_UNIT에서 잠재력 카테고리와 비교함(`decompiled/Star.Templets/Star.Templets.decompiled.cs:25805,25814,25838`). 추천 후보·성장 가능 검사도 이 메서드를 사용함(`decompiled/NKC/NKC.decompiled.cs:182425,313342`). 기존 레이시도 11064의 대상임.
- 네비게이터에는 여정 아르카나 편성기가 없음. 아르카나 보유나 같은 카테고리라는 이유로 전투 효과를 더하지 않음. `myinfo_stats.py`·`.js`와 `myinfo_combat.apply_potentials`는 실제 건틀렛 잠재력 ID·레벨을 사용함. `myinfo_reco.profile`도 같은 목록을 전달함. 표준 프리셋은 `build.py`의 별빛의 궤적 선택을 유지함.
- 합성 내 정보로 양쪽 레이시의 습득 11064를 엔진·JS 능력치·추천까지 확인했음. 기존 레이시 궁극기에서도 «멈추지 않는 펜»이 실제 발동하고 미습득 시 자동 부여하지 않음. 카테고리를 유닛 ID로 바꾸거나 서로의 스킬/잠재력을 복사하지 않았음.

## 13:27 핫픽스

- 오전 추출본과 구조 비교했음. MISSION_TEMPLET 15행(보상·태그), NORMAL_PRODUCT_TEMPLET 23행(가격 재화·상품)만 바뀜. Plain 변경 없음. 문자열은 가이드 한국어 제목·칭호 설명 2키 변경, SI_BUNNY_GIRL_A/B 삭제임.
- static-data ko/en 압축 문자열을 재생성함. 전투 자료로 수록하지 않던 미션·상품 표는 범위를 유지하고 변경 원문 행의 before/after만 `analysis/hotfix_20261203_rows.json`에 보관했음. 전투 관련 표 변경 없음. 별도 static-data 커밋, push 없음.

## 검증

- `tests/content_1203_test.py`·`.js`: 네 회랑의 화면/엔진 면역 일치, 실제 쿨타임 증가 차단 및 면역 제거 대조, 보정 함수 무력화 변이 검출, 언어 분리/옛 파일/별칭, 면역 간접 참조, 공용 카테고리와 습득 잠재력 적용.
- 관련 시험 12파일 통과. 전체 시험·전체 e2e는 실행하지 않았음. 시뮬 묶음·HTML 재생성했음. 독립 리뷰에서 중대 결함 없음을 확인하고 서명 불일치·빈 면역·다른 변형 누출 방지 시험을 보강했음. 실제 추출본으로 client_view도 별도 비공개 폴더에 생성했음.
