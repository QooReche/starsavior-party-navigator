# -*- coding: utf-8 -*-
"""게임 업데이트 후 데이터를 한 번에 다시 만든다(구조도·추천이 데이터에서 자동 갱신되도록).
사용: python -X utf8 -I tools/update.py [databook main.json(기본 rawdata/databook_main.json)] [--no-html]
  1) data/kinds.json (어나더/코즈믹/시프터)·data/power_penalty.json (전투력 보정 표)   2) synergy_tags.py (기능 태그)   3) tools/build_synergy_pairs.py (스킬 연계)
  4) rawdata/foe.js 가 있으면 tools/build_foe.py (스테이지별 적 정보)
  5) tools/build_quick_data.py (빠른 계산 재료 data/quick.json, 계수 보존) + tools/build_simpack.py (브라우저 시뮬 파일 목록 sim/manifest.json)
  6) build_skills.py·build_myinfo_view.py (공개 스킬·설명), build_party_html.py index.html
비공개 성장표·슬롯·전투 어댑터는 --static 또는 STARSAVIOR_STATIC으로 별도 생성함.
  옛 사전 계산(build_sim_results.py, data/sim)은 2026-10-20 퇴역 — 화면은 빠른 계산 + 브라우저 시뮬.
  엔진 규칙·적 데이터가 크게 바뀌면 빠른 계산 계수를 다시 맞춘다: tools/gen_quick_calib.py(약 15분) -> tools/calibrate_quick.py --write
입력(rawdata/에서 추적함): 팬 데이터북 data/main.js 를 JSON 으로 푼 파일(`window.__SSD.x={...}` 를 json.JSONDecoder().raw_decode 로 파싱),
                    rawdata/foe.js (데이터북 data/foe.js). 가이드 DB 가 바뀌면 data/db_tier.json·savior_reco.json·saviors_index.json·journey_priority.json(node tools/extract_journey_priority.js) 은 따로 갱신.
수동 보정은 data/synergy_overrides.json 에 적으면 다시 돌려도 유지된다."""
import json
import os
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, str(ROOT))
from tools.runtime import low_priority
from battlesim.fileio import atomic_open, read_json
PY = [sys.executable, "-X", "utf8", "-I"]


def run(*args):
    print("$", " ".join(os.path.basename(a) if os.sep in a else a for a in args))
    subprocess.run(PY + list(args), check=True, cwd=ROOT)


def load(p):
    return read_json(p) if os.path.exists(p) else []


def build_kinds(dbm, overrides):
    """단일 관측 분류에 근거가 있는 추가 태그를 더함(이름+부제당 여러 행)."""
    kinds = []
    seen = set()
    for u in dbm["units"]:
        t = dbm["rel"]["u"].get(str(u["id"]), {}).get("t")
        extra = overrides["units"].get(str(u["id"]), {})
        tags = ([t] if t in ("C", "A") else []) + extra.get("kinds", [])
        for tag in tags:
            key = (u["n"], u["ti"], tag)
            if key in seen:
                continue
            seen.add(key)
            row = {"name": u["n"], "sub": u["ti"], "kind": tag}
            if tag != t:
                row["source"] = extra["source"]
            kinds.append(row)
    return kinds


def update_foes(src):
    if os.path.exists(os.path.join(ROOT, "rawdata", "foe.js")):
        if os.environ.get('STARSAVIOR_STATIC'):
            run(os.path.join('tools', 'build_foe_immunity.py'))
        run(os.path.join("tools", "build_foe.py"))
        run(os.path.join("tools", "build_gimmicks.py"), "--savior", src)
        run(os.path.join("tools", "pack_gimmicks.py"))
        run(os.path.join("tools", "sim_damage.py"), "index", "--out", os.path.join(ROOT, "tools", "raw", "damage_index.json"))
        run(os.path.join("tools", "pack_damage.py"))
    else:
        print("rawdata/foe.js 없음 -> 적 정보(data/foe_stages.json)는 그대로 둠")


def main():
    low_priority()
    args = [a for i, a in enumerate(sys.argv[1:], 1) if not a.startswith("--") and sys.argv[i - 1] != "--sim-workers"]
    src = os.path.abspath(args[0]) if args else os.path.join(ROOT, "rawdata", "databook_main.json")
    if '--foe-only' in sys.argv:
        update_foes(src)
        run(os.path.join("tools", "build_quick_data.py"))
        return
    if os.environ.get('STARSAVIOR_STATIC') and not args:
        run(os.path.join('tools','build_savior_client.py'))
    old_syn = load(os.path.join(ROOT, "data", "synergy_pairs.json"))
    old_roster = {p["a"] for p in old_syn} | {p["b"] for p in old_syn}

    dbm = read_json(src)
    kinds = build_kinds(dbm, read_json(os.path.join(ROOT, "data", "kind_overrides.json")))
    with atomic_open(os.path.join(ROOT, "data", "kinds.json")) as f:
        json.dump(kinds, f, ensure_ascii=False, indent=1)
    print("kinds:", len(kinds))
    pp = {"_note": "databook topics.pen: [비율하한, 비율상한(만분율), 아군 피해 배율(만분율), 적 피해 배율]. 전투력 비율 = 내 파티 전투력 / 권장 전투력. 90% 이상은 보정 없음. 회복·보호막은 적용 안 됨.",
          "pen": dbm["topics"]["pen"], "tribe": dbm["topics"]["tribe"]}
    with atomic_open(os.path.join(ROOT, "data", "power_penalty.json")) as f:
        json.dump(pp, f, ensure_ascii=False, separators=(",", ":"))
    print("power_penalty:", len(pp["pen"]), "구간")

    run("synergy_tags.py", src)
    run(os.path.join("tools", "build_synergy_pairs.py"), src)
    update_foes(src)

    new_syn = load(os.path.join(ROOT, "data", "synergy_pairs.json"))
    key = lambda p: (p["a"], p["b"], p["type"])
    o, n = {key(p): p for p in old_syn}, {key(p): p for p in new_syn}
    changed = [k for k in n if k in o and (o[k]["strength"], o[k].get("conf")) != (n[k]["strength"], n[k].get("conf"))]
    new_chars = ({p["a"] for p in new_syn} | {p["b"] for p in new_syn}) - old_roster
    print(f"시너지 쌍: {len(old_syn)} -> {len(new_syn)} (추가 {len(set(n) - set(o))}, 삭제 {len(set(o) - set(n))}, 강도/신뢰 변경 {len(changed)}), 신규 구원자 키 {sorted(new_chars) or '없음'}")
    run(os.path.join("tools", "build_quick_data.py"))
    run(os.path.join("tools", "build_skills.py"), "--source", src)
    run(os.path.join("tools", "build_myinfo_view.py"), "--source", src)
    run(os.path.join("tools", "build_simpack.py"))
    if "--no-html" not in sys.argv:
        run("build_party_html.py", "index.html")


if __name__ == "__main__":
    main()
