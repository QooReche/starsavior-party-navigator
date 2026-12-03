# -*- coding: utf-8 -*-
"""게임 업데이트 후 최신 원본 자료를 내려받아 rawdata/ 를 갱신한다(요청은 필요한 만큼만).
  - 팬 데이터북(starsavior-databook.pages.dev): data/main.js -> tools/unwrap_ssd.py 로 rawdata/databook_main.json, data/foe.js -> rawdata/foe.js
  - 가이드 DB(starsavior-guide.github.io): app-core.js -> rawdata/guide_app-core.js (티어·주 사용 콘텐츠는 node tools/extract_guide_tier.js)
사용: python -X utf8 -I tools/fetch_sources.py [--dry]   (--dry 는 주소만 확인하고 내려받지 않음)
받은 날짜는 rawdata/sources.json 의 fetched 에 적는다(공략 DB 가 늦게 갱신될 수 있어 «언제 자료인가»를 파생 자료가 함께 싣는다).
받기에 실패하면 rawdata 는 그대로 두고 sources.json 에 last_attempt·error 만 적는다 — DB 를 참조하는 작업은 그 사본으로 진행하고 실패 사실을 보고한다(HANDOFF 환경·주의).
주의: 원본 사이트 구조가 바뀌면 정규식이 실패할 수 있다. 데이터북·가이드 DB 재사용은 사용자가 허락받은 것으로 확인됨(2026-10-19)."""
import os
import re
import sys
import datetime
import json
import time
import urllib.request
from urllib.parse import urljoin, urlparse

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, ROOT)
from battlesim.fileio import atomic_json, atomic_text
from tools.unwrap_ssd import unwrap
RAW = os.path.join(ROOT, "rawdata")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"}
DB = "https://starsavior-databook.pages.dev/"
GUIDE = "https://starsavior-guide.github.io/"
DRY = "--dry" in sys.argv


def get(url):
    print("GET", url)
    if DRY:
        return ""
    time.sleep(0.4)
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
        return r.read().decode("utf-8")


def split_databook(html):
    """2026-12 페이지별 Object.assign 조각 + uf가 지정하는 구원자 상세."""
    pages = [DB]
    for href in re.findall(r'<a\b[^>]*href="([^"]+)"[^>]*data-tab=', html):
        url = urljoin(DB, href)
        if urlparse(url).netloc == urlparse(DB).netloc and not urlparse(url).fragment and url not in pages:
            pages.append(url)
    merged, scripts, versions = {}, set(), {}
    for url in pages:
        page = html if url == DB else get(url)
        for src in re.findall(r'<script\b[^>]*src="([^"]+)"', page):
            script = urljoin(url, src)
            path = urlparse(script).path
            if not path.startswith('/data/') or '/u/' in path or script in scripts:
                continue
            scripts.add(script)
            js = get(script)
            for m in re.finditer(r'__SSV\s*=\s*Object\.assign\(window\.__SSV\|\|\{\},', js):
                versions.update(json.JSONDecoder().raw_decode(js[m.end():])[0])
            if '__SSD.main=' in js:
                merged.update(unwrap(js))
    if DRY:
        return None, None
    roster = merged.get('units', [])
    for key, (stem, version) in merged.get('uf', {}).items():
        if not re.fullmatch(r'[0-9-]+', stem) or not re.fullmatch(r'[0-9a-f]+', version):
            raise ValueError('잘못된 구원자 조각 주소: ' + key)
        js = get(urljoin(DB, f'data/u/{stem}.js?v={version}'))
        matches = list(re.finditer(r'M\.units\[(\d+)\]\s*=\s*', js))
        if not matches:
            raise ValueError('구원자 상세 없음: ' + key)
        for m in matches:
            unit = json.JSONDecoder().raw_decode(js[m.end():])[0]
            idx = int(m[1])
            if idx >= len(roster) or (unit['id'], unit['v']) != (roster[idx]['id'], roster[idx]['v']):
                raise ValueError('구원자 상세 색인 불일치: ' + key)
            roster[idx] = unit
    if not roster or any(u.get('_lt') or not u.get('sk') or 'ef' not in u['sk'][0] for u in roster):
        raise ValueError('구원자 상세 자료 미완성')
    if not all(k in merged for k in ('units', 'dict', 'topics', 'rel', 'stat')):
        raise ValueError('페이지별 자료 필수 키 누락')
    if 'foe' not in versions:
        raise ValueError('페이지별 자료 foe 버전 없음')
    return merged, get(urljoin(DB, 'data/foe.js?v=' + versions['foe']))


def main():
    html = get(DB)
    m = re.search(r'src="(data/main\.js[^"]*)"', html)
    if not m and not DRY:
        main_data, foe_js = split_databook(html)
        foe = unwrap(foe_js).get('foe', {})
        if not all(k in foe for k in ('u', 's', 'g')):
            raise ValueError('foe.js 필수 자료 누락')
        fetch_guide(main_data, foe_js)
        return
    main_url = DB + (m.group(1) if m else "data/main.js")
    main_js = get(main_url)
    # foe.js 버전 키는 main.js 의 window.__SSV={"foe":"…"} 에 있다(app.js 가 'data/'+key+'.js?v='+__SSV[key] 로 조립). 2026-10 확인
    mf = re.search(r'__SSV\s*=\s*\{[^}]*"foe"\s*:\s*"(\w+)"', main_js)
    if not DRY and not mf:
        sys.exit("main.js 에서 foe.js 버전 키(__SSV.foe)를 찾지 못함 — 사이트 구조 변경 확인 필요")
    foe_url = DB + "data/foe.js" + ("?v=" + mf.group(1) if mf else "")
    if not DRY:
        main_data = unwrap(main_js)
        if not all(k in main_data for k in ('units', 'dict', 'topics')):
            raise ValueError('main.js 필수 자료 누락')
        foe_js = get(foe_url)
        foe = unwrap(foe_js).get('foe', {})
        if not all(k in foe for k in ('u', 's', 'g')):
            raise ValueError('foe.js 필수 자료 누락')
    else:
        print("GET", main_url, "\nGET", foe_url)
    fetch_guide(main_data if not DRY else None, foe_js if not DRY else None)


def fetch_guide(main_data, foe_js):
    gh = get(GUIDE)
    gm = re.search(r'src="([^"]*app-core\.js[^"]*)"', gh)
    core_url = GUIDE + (gm.group(1).lstrip("./") if gm else "app-core.js")
    if not DRY:
        core_js = get(core_url)
        for name in ('GROWTH_PRIORITY', 'MAIN_CONTENTS'):
            if not re.search(r'const\s+' + name + r'\s*=\s*\{[\s\S]*?^};', core_js, re.M):
                raise ValueError('가이드 DB 구조 변경: ' + name)
        # 모든 수신·구조 확인이 끝난 뒤 각 파일을 교체함.
        atomic_json(os.path.join(RAW, 'databook_main.json'), main_data)
        atomic_text(os.path.join(RAW, 'foe.js'), foe_js)
        atomic_text(os.path.join(RAW, 'guide_app-core.js'), core_js.rstrip() + '\n')
        record(fetched=datetime.date.today().isoformat(), last_attempt=datetime.date.today().isoformat(), error=None)
    else:
        print("GET", core_url)
    print("다음: node tools/extract_guide_tier.js  ->  python -X utf8 -I tools/update.py")


def record(**kw):
    """rawdata/sources.json 갱신: fetched = 마지막으로 받은 날짜(성공), last_attempt·error = 마지막 시도(실패면 사유)"""
    p = os.path.join(RAW, 'sources.json')
    try:
        with open(p, encoding='utf-8') as f:
            cur = json.load(f)
    except (OSError, ValueError):
        cur = {}
    cur.update(kw)
    atomic_json(p, cur)


if __name__ == "__main__":
    try:
        main()
    except (Exception, SystemExit) as ex:
        if not DRY and not (isinstance(ex, SystemExit) and ex.code in (0, None)):
            record(last_attempt=datetime.date.today().isoformat(), error=str(ex)[:300])
            print('받기 실패 — rawdata 는 그대로 둠. rawdata/sources.json 에 기록:', str(ex)[:300])
        raise
