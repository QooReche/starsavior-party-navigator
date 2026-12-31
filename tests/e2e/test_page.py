# -*- coding: utf-8 -*-
"""웹 페이지(index.html) Playwright + Chromium 시험.

준비: docs/PORTING.md 7절의 PowerShell 가상환경·PLAYWRIGHT_BROWSERS_PATH 안내 참조하기.
index.html·data/quick.json·sim/manifest.json을 생성한 뒤 해당 가상환경의 Python으로 실행하기.
실행: python -X utf8 tests/e2e/test_page.py [--shots 폴더] [이름 일부 ...]

127.0.0.1의 포트를 직접 소유하는 서버를 띄우고 브라우저 종료 뒤 닫음. 시험·자식 프로세스는 IDLE로 실행함.
스크린샷은 --shots를 권장하며, 생략하면 임시 디렉터리를 사용함. 필터 0건은 실패함.
"""
import datetime as _dt
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import traceback
import json
import os
import random
import socket
import sys
import tempfile
import time
import threading
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
if os.path.isdir(r"E:\AI_mk2\_env\pw-browsers"):
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", r"E:\AI_mk2\_env\pw-browsers")


from tools.runtime import low_priority


class TestHTTPServer(ThreadingHTTPServer):
    # Windows SO_REUSEADDR can let two servers bind the same port. Own it until close.
    allow_reuse_address = False
    request_queue_size = 128

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class TestHandler(SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def handle(self):
        try:
            super().handle()
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            pass  # Browser cancellation / page close during a download.


@contextmanager
def test_server():
    # Bind once, without the free-port probe / child startup race. Avoid Chromium's blocked ports.
    for _ in range(100):
        try:
            srv = TestHTTPServer(("127.0.0.1", random.SystemRandom().randint(20000, 60000)),
                                 partial(TestHandler, directory=ROOT))
            break
        except OSError as ex:
            if ex.errno not in (13, 98, 10013, 10048):
                raise
    else:
        raise RuntimeError("시험 서버 포트를 확보하지 못했음")
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = "http://127.0.0.1:%d" % srv.server_port
    try:
        with urllib.request.urlopen(urllib.request.Request(base + "/index.html", method="HEAD"), timeout=10) as response:
            assert response.status == 200
        yield base
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)
        assert not thread.is_alive(), "시험 서버 종료 실패"


class Ctx:
    def __init__(self, base, shots):
        self.base, self.shots = base, shots
        self.errors = []
        self.requests = {}
        self.network = []


def attach(page, ctx):
    page.on("console", lambda m: ctx.errors.append("console: %s [%s]" % (m.text, m.location)) if m.type == "error" else None)
    page.on("pageerror", lambda e: ctx.errors.append("pageerror: %s" % e))
    # Context events include worker requests; page-only listeners miss engine downloads.
    def finished(request):
        ctx.requests.pop(request, None)

    def failed(request):
        ctx.network.append("%s %s (%s): %s" % (request.method, request.url, request.resource_type, request.failure))
        finished(request)

    page.context.on("request", lambda r: ctx.requests.update({r: "%s %s (%s)" % (r.method, r.url, r.resource_type)}))
    page.context.on("requestfinished", finished)
    page.context.on("requestfailed", failed)


def settle(page):
    """디바운스(150ms)가 끝날 때까지"""
    page.wait_for_timeout(450)


def open_fold(page, key):
    fold = page.locator(f'details[data-fold="{key}"]')
    if not fold.evaluate('e=>e.open'):
        fold.locator(':scope > summary').click()


def choose(page, content, query):
    # Display titles include season/open-state suffixes; content.name is stable.
    # Callers may also pass the display title prefix (e.g. '길드방어전' for '길드방어전(시즌5 …)').
    index = page.evaluate('name=>contents.findIndex(c=>c.name===name)', content)
    if index >= 0:
        page.select_option("#content", value=str(index))
    else:
        labels = page.eval_on_selector_all("#content option", "o => o.map(x => x.textContent)")
        label = next((l for l in labels if l == content or l.startswith(content + "(")), None)
        assert label is not None, content
        page.select_option("#content", label=label)
    settle(page)
    # 스테이지 검색은 메뉴 밖 첫 줄에 있다(11/13 복원). 스테이지가 적은 콘텐츠는 검색창이 없으니 목록에서 고른다
    if page.locator("#q").is_visible():
        page.fill("#q", query)
        settle(page)
        page.select_option("#stage", index=0)
    else:
        idx = page.evaluate("q => cur.findIndex(s => (s.tabLabel+' '+(s.label||'')+' '+s.name).includes(q))", query)
        assert idx >= 0, query
        page.select_option("#stage", index=idx)
    page.dispatch_event("#stage", "change")
    settle(page)


FIXTURES = os.path.join(ROOT, "tests", "fixtures")
SYNTH = os.path.join(FIXTURES, "myinfo_synthetic.json")         # 8명(가상 계정)
FULL = os.path.join(FIXTURES, "myinfo_full_roster.json")         # 페이지 로스터 57명 전원(가상 값). 로스터가 늘면 다시 만들 것
# 새 탭의 첫 문서에서만 localStorage 를 채운다(sessionStorage 표지) — 새로고침·같은 탭 이동 때 화면이 쓴 값을 덮지 않게
SEED_JS = """(s => { try { if (sessionStorage.getItem('__pn_seed')) return; sessionStorage.setItem('__pn_seed', '1');
  for (const [k, v] of Object.entries(s)) localStorage.setItem(k, v) } catch (e) {} })(%s)"""
SIM_DONE_JS = """ps => !document.querySelector('[data-k="progress"]') && ps.every(p =>
  (document.querySelector('.party[data-party="' + p + '"] [data-k="simstate"]') || {}).dataset?.state === 'done')"""


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def current_guild():
    """현재 길드 시즌 정본(data/guild_current.json 이 가리키는 시즌 파일). 시즌이 바뀌어도 기대값을 여기서 읽는다."""
    import guild_defense
    data = os.path.join(ROOT, "data")
    sid = load_json(os.path.join(data, "guild_current.json"))["seasonId"]
    g = guild_defense.load(os.path.join(data, "guild_seasons", "%d.json" % sid))
    assert g["season"]["id"] == sid
    return g


def seed(page, info=None, simauto="0", excl=None, extra=None):
    """화면이 읽는 저장값(pn.*)을 첫 로드 전에 넣는다. 옛 simauto "0"도 호환 검증용으로 유지함."""
    s = dict(extra or {})
    if info:
        s["pn.myinfo"] = json.dumps(load_json(info), ensure_ascii=False)
    if simauto is not None:
        s["pn.simauto"] = simauto
    if excl is not None:
        s["pn.excl"] = json.dumps(excl)
    page.add_init_script(SEED_JS % json.dumps(s, ensure_ascii=False))


def wait_myinfo(page, timeout=60000):
    page.wait_for_function("() => window._ready && MI.info && MI.growth && !MI.pending", timeout=timeout)


def wait_sim_done(page, parties=(1,), timeout=600000):
    """예선(1파티)·본선이 모두 끝나 진행 화면이 사라지고 결과의 시뮬 줄이 「시뮬 완료」"""
    page.wait_for_function(SIM_DONE_JS, arg=list(parties), timeout=timeout)


def open_page(browser, ctx, query="", viewport=None, info=FULL, simauto="0", excl=None, setup=None, wait=True, raid_ui=False, season_bypass=True, has_touch=False, manual_sim=None):
    """내 정보(기본: 로스터 전원 가상 계정)를 넣고 연다. 정보가 없으면 안내에서 표준 추천을 시작한다.
    ?auto=1 = 버튼 없이 바로 계산(버튼 흐름은 test_press_to_compute).
    수동 계산 시험은 자동 예약 함수만 대체함. 실제 자동 실행 검증은 manual_sim=False로 연다.
    기존 호출의 simauto="0"은 수동 시험 예약 방식의 기본값으로만 사용하며 제품 저장값 동작과 무관함."""
    page = browser.new_page(viewport=viewport or {"width": 1280, "height": 900}, has_touch=has_touch)
    if os.environ.get('PN_E2E_WORKERS') == '1':
        page.add_init_script("Object.defineProperty(navigator,'hardwareConcurrency',{get:()=>2});Object.defineProperty(navigator,'deviceMemory',{get:()=>1});")
    elif os.environ.get('PN_E2E_LOW_MEMORY') == '1':
        # 실제 시뮬은 워커 2개로 제한해 전체 e2e의 메모리와 실행 시간을 함께 관리함.
        page.add_init_script("Object.defineProperty(navigator,'hardwareConcurrency',{get:()=>3});Object.defineProperty(navigator,'deviceMemory',{get:()=>2});")
    attach(page, ctx)
    seed(page, info, simauto, excl)
    if manual_sim if manual_sim is not None else simauto == "0":
        page.add_init_script("document.addEventListener('DOMContentLoaded',()=>{simAutoOn=()=>SIMQ.auto||SIMQ.kick;},{once:true})")
    if not raid_ui:
        page.add_init_script("window.__legacyRaid = 1")   # 코스모 시즌 화면 대신 옛 스테이지 화면(보스별 추천 시험용)
    if setup:
        setup(page)
    if "auto=" not in query:
        query += ("&" if "?" in query else "?") + "auto=1"
    # These are recommendation regressions. The half-start/navigation suite lives
    # in test_direct_party.py; explicitly enter recommendation mode here.
    if 'auto=0' in query and 'pm=' not in query:
        query += '&pm=reco'
    if season_bypass:
        query += ("&" if "?" in query else "?") + "dev=1"
    page.goto(ctx.base + "/index.html" + query)
    if not wait:
        page.wait_for_function("() => window._ready")
        return page
    wait_myinfo(page)
    settle(page)
    page.wait_for_selector('#out .party[data-team] .rowcards .gc', timeout=30000)
    settle(page)
    return page


# ---------------------------------------------------------------- 시험
def test_python_js_topk_parity(browser, ctx):
    """여러 보유 필터에서 브라우저 topParties 상위 10 = 파이썬 top_parties 상위 10(조합·순서·점수)"""
    import reco_check as bsr
    import party_reco as pr
    roster = [s["key"] for s in pr.load()[0]]
    page = open_page(browser, ctx)
    cases = [("코스모 게이트", "길레 2단계", "cosmo", "길레"), ("플래시 포인트", "매니저 그레고리 Ⅰ", "rush", "매니저 그레고리"),
             ("작전 (일반)", "SECTOR 1-1", "op", "NOA 상업지구")]
    rng = random.Random(7)
    filters = [roster, sorted(rng.sample(roster, 40)), sorted(rng.sample(roster, 24))]
    bad, n = [], 0
    for cname, q, fk, tab in cases:
        choose(page, cname, q)
        stname = page.evaluate("() => cur[document.getElementById('stage').value].name")
        st = bsr.stage_obj(fk, tab, stname)
        for own in filters:
            js = page.evaluate("(o) => window.PN.topKeys(o, 10)", own)
            cands, dp = bsr.candidates(fk, tab, st)
            cands = [x for x in cands if x["s"]["key"] in set(own)]
            b = bsr.base()
            py = [(bsr.ckey(c), v) for c, v, _ in pr.top_parties(cands, b["cfg"], b["tags"], dp, 10)]
            n += 1
            if [x["key"] for x in js] != [k for k, _ in py] or any(abs(x["v"] - v) > 1e-9 for x, (_, v) in zip(js, py)):
                bad.append((q, len(own), [x["key"] for x in js][:2], [k for k, _ in py][:2]))
    page.close()
    return not bad, "대조 %d건, 불일치 %d %s" % (n, len(bad), bad[:2])


def quick_rows(page, party=1):
    return page.evaluate("""p => {const root=document.querySelector('.party[data-party="'+p+'"]'),v=root.querySelector('.mi-verdict');return [[root.dataset.team,v.dataset.state,v.innerText],...[...root.querySelectorAll('.qbox .qrow[data-key]')].map(r=>[r.dataset.key,r.querySelector('.qsim')?.dataset.sim||'pending',r.innerText])]}""", party)


def test_quick_default(browser, ctx):
    """새 기본: 맨 위 「이 스테이지 추천(빠른 계산)」에 1안+차선, 아래 상세 팀 = 1안, 콘솔 오류 0"""
    ctx.errors.clear()
    page = open_page(browser, ctx)
    page.wait_for_selector('.party[data-party="1"] .qbox .qrow')
    rows = quick_rows(page)
    shown = page.get_attribute('.party[data-party="1"]', "data-team")
    choose(page, "코스모 게이트", "길레 2단계")
    rows2 = quick_rows(page)
    shown2 = page.get_attribute('.party[data-party="1"]', "data-team")
    page.screenshot(path=os.path.join(ctx.shots, "desktop_quick_cosmo_gille2.png"), full_page=True)
    errs = list(ctx.errors)
    page.close()
    ok = len(rows) >= 2 and shown == rows[0][0] and len(rows2) >= 2 and shown2 == rows2[0][0] and not errs
    return ok, "1-1 %d안 (%s) / 길레2 %d안 (%s) / 상세 = 1안 %s / 오류 %d" % (len(rows), rows and rows[0][1], len(rows2), rows2 and rows2[0][1],
                                                                       shown == (rows and rows[0][0]) and shown2 == (rows2 and rows2[0][0]), len(errs))


def roster_keys():
    import party_reco as pr
    return [s["key"] for s in pr.load()[0]]


def test_quick_owned_small(browser, ctx):
    """내 정보 탭 「추천」 토글로 6명만 남기면(저장값 pn.excl 복원) 추천 팀은 그 6명 안에서만, 「모두 다시 넣기」로 복구"""
    roster = roster_keys()
    keep = roster[:6]
    owned_count = len(load_json(FULL)['units'])
    excluded_count = len(roster) - len(keep)
    page = open_page(browser, ctx, excl=[k for k in roster if k not in keep])
    choose(page, "코스모 게이트", "길레 2단계")
    page.wait_for_selector('.party[data-party="1"] .qbox .qrow')
    rows = quick_rows(page)
    inside = all(set(r[0].split(",")) <= set(keep) for r in rows)
    chip = page.inner_text("#mi-chip")
    own = page.evaluate("() => [...document.querySelectorAll('#own input:checked')].map(x => x.dataset.k)")
    page.click("#tab-info")
    off = page.locator(".mi-pick.off").count()
    page.click("#mi-excl button[data-exclclear]")
    settle(page)
    back = page.evaluate("() => [EXCL.size, JSON.parse(localStorage.getItem('pn.excl')), document.querySelectorAll('#own input:checked').length]")
    page.close()
    # 추천 제외는 전체 로스터 기준이고, 내 정보 카드·복구 보유 수는 가상 계정 기준임.
    ok = (len(rows) >= 1 and inside and sorted(own) == sorted(keep)
          and f"제외 {excluded_count}명" in chip and off == owned_count - len(keep)
          and back == [0, [], owned_count])
    return ok, "남긴 6명 -> %d안, 6명 안 %s, 보유 %d, 칩 %s, 꺼진 카드 %d, 다시 넣기 %s" % (len(rows), inside, len(own), chip, off, back)


# test_quick_growth 삭제: 육성 가정(평균·덜 키움·넉넉히)과 「내 파티 전투력」 입력이 화면에서 없어졌다(추천은 내 정보로만, #grow 는 숨김).
# test_savior_power 삭제: 서랍의 구원자별 전투력 입력(#pwl)이 없어졌다(전투력은 내 정보에서 계산).


def test_browser_sim(browser, ctx):
    """「시뮬로 확인」: Pyodide 로 파이썬 엔진을 돌려(예선 뒤 본선) 보인 팀 모두 클리어 확률·95% 구간, 파이썬 결과와 같음, 내 정보 최종 능력치 입력, 콘솔 오류 0, 이 사이트 밖 요청 0"""
    ctx.errors.clear()
    page = open_page(browser, ctx)
    ext = []      # 엔진을 이 사이트 밖에서 받으면 안 된다(lib/pyodide, 2026-10-21)
    page.context.on("request", lambda r: ext.append(r.url) if not r.url.startswith(ctx.base) and not r.url.startswith("data:") and not r.url.startswith("blob:") else None)
    page.wait_for_selector('.party[data-party="1"] .qbox .qrow')
    t0 = time.time()
    page.click('.party[data-party="1"] button[data-sim="1"]')
    wait_sim_done(page)
    dt = time.time() - t0
    n = len(quick_rows(page))
    nsim = page.locator('.party[data-party="1"] .qsim[data-sim]').count()
    txt = page.inner_text('.party[data-party="1"] .mi-verdict')
    stats_title = page.get_attribute('.party[data-party="1"] .mi-verdict .ux-help', 'data-help')
    state = page.get_attribute('.party[data-party="1"] [data-k="simstate"]', 'data-state')
    page.screenshot(path=os.path.join(ctx.shots, "desktop_browser_sim.png"), full_page=False)
    last = page.evaluate("() => { const L = window.PN_SIMQ.lastReq; return {req: L.req, res: Object.fromEntries(Object.entries(L.sigs).map(([k, s]) => [k, window.PN_SIMQ.res[s]]))} }")
    errs = list(ctx.errors)
    page.close()
    # 같은 입력·같은 시드로 이 PC 의 파이썬 엔진을 돌려 브라우저(Pyodide) 결과와 대조
    from battlesim import web
    same = []
    for t in last["req"]["teams"]:      # 브라우저와 같은 진입점·옵션으로 이 PC 에서 다시 돌림
        opt = dict(last["req"]["options"], **t.get("options", {}))
        opt['rules_override'] = dict(last["req"]["options"].get('rules_override', {}), **t.get('options', {}).get('rules_override', {}))
        r = json.loads(web.run_auto(last["req"]["stage"], t["party"], last["req"]["n_runs"], last["req"]["seed"], json.dumps(opt)))
        b = last["res"][t["key"]]
        same.append(r["clear"] == b["clear"] and r["ttk"] == b["ttk"] and r["u"] == b["u"] and r['bs'] == b['bs'])
    # 내 정보 모드: 시뮬 입력은 표준 육성 가정이 아니라 내 정보 최종 능력치(build none + stats_final)
    spec_same = [all(u.get("build") == "none" and u.get("stats_final") for u in t["party"]["units"]) for t in last["req"]["teams"]]
    ok = ("클리어" in txt and "95% 구간" in stats_title and "95% 구간" not in txt and state == "done" and not errs and same and all(same) and nsim == n - 1
          and all(spec_same) and not ext)
    return ok, "%d팀(시뮬 줄 %d) %.0f초 / 파이썬 결과 같음 %s / 최종 능력치 입력 %s / %s / 바깥 요청 %s / 오류 %s" % (
        n, nsim, dt, same, spec_same, " ".join(txt.split())[:60], ext[:3], errs[:2])


def test_browser_sim_blocked(browser, ctx):
    """엔진 내려받기가 막히면 「시뮬 실패 · 다시 시도」, 빠른 계산 추천은 그대로(codex 안전장치 2)"""
    def block(pg):
        pg.route("**/lib/pyodide/**", lambda r: r.abort())
        pg.context.route("**/lib/pyodide/**", lambda r: r.abort())
    page = open_page(browser, ctx, setup=block)
    n = len(quick_rows(page))
    page.click('.party[data-party="1"] button[data-sim="1"]')
    page.wait_for_function("() => document.querySelector('[data-k=\"simstate\"]')?.dataset.state === 'error'", timeout=120000)
    retry = page.locator('.party[data-party="1"] button[data-sim="1"]').count()
    n2 = len(quick_rows(page))
    page.close()
    ctx.errors.clear()
    return retry == 1 and n2 == n, "실패 표시 + 다시 시도 버튼 %d, 빠른 계산 %d안 유지 %s" % (retry, n2, n2 == n)


def test_sim_timeout_partial(browser, ctx):
    """실제 UI 중단 경로: 예선 한 팀 완료 뒤 「지금까지 결과로 보기」→부분 순위, 본선 한 팀 완료 뒤 시간 초과→부분 결과 표시→남은 팀만 재시도."""
    page = open_page(browser, ctx)
    page.clock.install()
    page.evaluate("""() => {
      window.__workers=[];window.__posts=[];
      window.Worker=class {
        constructor(){__workers.push(this)}
        postMessage(req){this.req=req;__posts.push({w:this,req})}
        terminate(){this.stopped=true}
      };
      // 작업자는 팀을 하나씩 받는다(대기열): __serve = 지금 맡은 팀의 결과 + done → 다음 팀을 받는다
      window.__busy=()=>__workers.filter(w=>!w.stopped&&w._job!=null);
      window.__ready=()=>__workers.forEach(w=>{if(!w.stopped&&w.req)w.onmessage({data:{type:'stage',msg:'준비 끝'}})});
      window.__sent=id=>__posts.filter(p=>p.req.id===id);
      window.__serve=w=>{const r=w.req;w.onmessage({data:{type:'team',id:r.id,job:r.job,key:r.teams[0].key,
        result:{n:r.n_runs,clear:0.75,prog:0.9,progs:[0.8,1],via:{coop:0},ci:[0.65,0.85],ttk:10}}});w.onmessage({data:{type:'done',id:r.id,job:r.job}})};
      if(!simScreen(1))throw Error('예선 시작 실패');
      __ready();__workers[0].onmessage({data:{type:'team',id:__workers[0].req.id,job:__workers[0].req.job,key:__workers[0].req.teams[0].key,
        result:{n:8,clear:0.75,prog:0.9,progs:[0.8,1],via:{coop:0},ci:[0.65,0.85],ttk:10}}});
    }""")
    page.clock.run_for(200000)                              # 예선엔 60초 상한이 없다(무진행 상한 240초 전)
    assert page.evaluate("() => SIMQ.busy===1 && SIMQ.screening && !Object.values(SIMQ.scr).some(s=>s.done)")
    page.evaluate("() => scrStop()")
    assert page.evaluate("""() => Object.values(SIMQ.scr).some(s=>s.done && s.short && s.order.length===1)
      && __workers.every(w=>w.stopped) && Object.keys(SIMQ.res).length===0 && SIMQ.err===''""")
    page.evaluate('() => {window.__workers=[];window.__posts=[]}')
    page.click('.party[data-party="1"] [data-sim="1"]')
    # 본선: 팀마다 작업자에 나눠 맡긴다(작업자는 팀 수보다 많지 않음). 한 팀만 끝내고 나머지는 소식이 없다
    assert page.evaluate('() => SIMQ.lastReq.req.teams.length===3 && __workers.length<=3 && __posts.every(p=>p.req.teams.length===1&&p.req.n_runs===100)')
    page.evaluate("""() => {window.__firstKey=__workers[0].req.teams[0].key;window.__firstWorkers=__workers.slice();__ready();__serve(__workers[0])}""")
    assert page.evaluate('() => Object.keys(SIMQ.res).length') == 1
    page.clock.run_for(240000)
    page.wait_for_selector('[data-k="simstate"][data-state="error"]')
    assert '끝난 팀은 이어서 계산함' in page.locator('[data-k="simstate"]').inner_text()
    assert page.locator('[data-k="progress"]').count() == 0
    assert '75%' in page.locator('.party[data-party="1"] .mi-verdict').inner_text()
    assert page.locator('.party[data-party="1"] .alternatives .qrow .qt:has-text("계산 전")').count() == 2
    # 멈춘(바쁜) 작업자만 끄고, 팀을 끝내고 놀던 작업자는 다음 계산이 다시 쓴다(HANDOFF 27②)
    assert page.evaluate('() => __workers.slice(1).every(w=>w.stopped) && !__workers[0].stopped && SIMQ.busy===null && SIMQ.pool.length===1')
    page.click('.party[data-party="1"] [data-sim="1"]')
    assert page.evaluate("""() => SIMQ.lastReq.req.teams.length===2 && !SIMQ.lastReq.req.teams.some(t=>t.key===__firstKey)
      && __workers.length>__firstWorkers.length""")
    page.evaluate("""() => {
      const old=__firstWorkers.find(w=>w.stopped&&w.req&&w.req.teams[0].key!==__firstKey);if(!old)throw Error('끊긴 작업자 없음');__serve(old);   // 끊긴(꺼진) 요청의 작업자가 늦게 보낸 결과·done — 놀던 작업자는 재사용돼 현재 요청을 맡고 있음
      if(Object.keys(SIMQ.res).length!==1 || SIMQ.busy!==1)throw Error('늦은 결과가 현재 요청을 바꿈');
      __ready();for(let g=0;g<20&&__busy().length;g++)__serve(__busy()[0]);
    }""")
    # 본선 뒤 자리·리더 비교(현장 재조사)도 같은 가짜 작업자로 끝낸다
    for _ in range(200):
        if page.evaluate(SIM_DONE_JS, [1]):
            break
        page.evaluate("() => {__ready();for(let g=0;g<50&&__busy().length;g++)__serve(__busy()[0])}")
        page.clock.run_for(500)
    wait_sim_done(page, timeout=10000)
    assert page.locator('.party[data-party="1"] .qrow[data-key] .qsim').count() == 2
    assert '75%' in page.locator('.party[data-party="1"] .mi-verdict').inner_text()
    assert not ctx.errors, ctx.errors
    page.close()
    return True, '예선 부분 순위→본선 시간 초과→1팀 결과·안내→2팀 재시도 완료, 늦은 메시지 무시'


def press(page, selector, between):
    """실제 마우스로 누른다: 내림 → between(JS) 실행 → 올림. 그 사이 단추가 다시 그려지면 클릭이 안 먹는다."""
    page.locator(selector).scroll_into_view_if_needed()
    box = page.locator(selector).bounding_box()
    x, y = box['x'] + box['width'] / 2, box['y'] + box['height'] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.evaluate(between)
    page.mouse.up()


def test_screen_stop_notice(browser, ctx):
    """예선은 끝까지 돈다(390px): 진행 막대·남은 시간·「지금까지 결과로 보기」→ 끝난 팀으로 순위·본선 → 결과 위 「중간에 멈춰서 후보 N/M팀만 확인했음 · 끝까지 확인」→ 안 돈 팀만 이어서 → 안내 사라짐.
    단추는 실제 마우스로 누른다: 누르고 있는 사이 팀 결과가 오거나 단계가 바뀌어도(진행 칸 갱신) 클릭이 먹어야 한다."""
    page = open_page(browser, ctx, viewport={'width': 390, 'height': 844})
    page.evaluate("""() => {
      window.__workers=[];window.__posts=[];
      window.Worker=class {
        constructor(){__workers.push(this)}
        postMessage(req){this.req=req;this.cursor=0;__posts.push({w:this,req})}
        terminate(){this.stopped=true}
      };
      // __serve는 현재 묶음의 다음 팀 하나를 완료한다. 묶음 끝의 done 뒤 다음 요청을 받는다.
      window.__busy=()=>__workers.filter(w=>!w.stopped&&w._job!=null);
      window.__ready=()=>__workers.forEach(w=>{if(!w.stopped&&w.req)w.onmessage({data:{type:'stage',msg:'준비 끝'}})});
      window.__sent=id=>__posts.filter(p=>p.req.id===id);
      // 적은 워커에서는 요청 하나에 여러 팀이 묶임. 한 팀씩 응답하고 묶음 끝에만 done을 보냄.
      window.__serve=(w,clear=0.25)=>{const r=w.req,t=r.teams[w.cursor++];w.onmessage({data:{type:'team',id:r.id,job:r.job,key:t.key,
        result:{n:r.n_runs,clear,prog:0.6,progs:Array(r.n_runs).fill(.6),via:{coop:0},ci:[0.1,0.4],ttk:30,raw:'[]'}}});if(w.cursor===r.teams.length)w.onmessage({data:{type:'done',id:r.id,job:r.job}})};
      // 지금 단계(요청 하나)의 일을 모두 끝낸다
      window.__finishAll=()=>{const id=SIMQ.requestId;__ready();for(let g=0;g<2000&&SIMQ.requestId===id&&__busy().length;g++)__serve(__busy()[0])};
      simAuto(true);run();
    }""")
    page.wait_for_function('() => SIMQ.screening && __busy().length>0', timeout=10000)
    page.evaluate("() => {__ready();for(let i=0;i<7;i++){const ws=__busy();__serve(ws[i%ws.length])}}")
    # 진행 글자·남은 시간은 SearchExecutor.PAINT_MS(200ms) 간격으로만 다시 그린다(훑기 A-1) → 끝 갱신을 기다린 뒤 읽는다(2초 넘으면 그대로 읽어 실패로 드러남)
    try:
        page.wait_for_function("() => /거르는 중 7\\//.test(document.querySelector('#out [data-k=\"progress\"] [data-k=\"simstate\"]')?.textContent||'')", timeout=2000)
    except Exception:
        pass
    first = page.evaluate("""() => {const st=cur[$('stage').value],sc=SIMQ.scr[scrKey(st,1)],id=SIMQ.requestId;
      const pg=document.querySelector('#out [data-k="progress"]'),bt=pg&&pg.querySelector('button[data-scrstop]'),r=bt&&bt.getBoundingClientRect();
      return {sent:Object.keys(sc.res).length,total:sc.total,runs:[...new Set(__sent(id).map(p=>p.req.n_runs))],
        bar:!!(pg&&pg.querySelector('.pbar')),eta:!!(pg&&pg.querySelector('[data-k="eta"]')),state:pg?pg.querySelector('[data-k="simstate"]').textContent:'',
        stop:bt?bt.textContent:'',right:r?r.right:999,inner:innerWidth}}""")
    page.screenshot(path=os.path.join(ctx.shots, 'screen_progress_390.png'), full_page=False)
    # 누르고 있는 사이(마우스 내림~올림) 팀 결과 3개가 더 온다 → 그래도 클릭이 먹는다
    press(page, '#out [data-k="progress"] button[data-scrstop]',
          "() => {for(let i=7;i<10;i++){const ws=__busy();__serve(ws[i%ws.length])}}")
    stopped = page.evaluate("""() => {const st=cur[$('stage').value],sc=SIMQ.scr[scrKey(st,1)];
      return {done:sc.done,short:sc.short,order:sc.order.length,seen:Object.keys(sc.res).length,err:SIMQ.err}}""")
    # 멈춘 뒤 자동으로 본선(상위 팀 100판)이 이어진다 → 가짜 결과로 끝낸다
    for _ in range(40):
        page.evaluate('() => __finishAll()')
        if page.locator('.party[data-party="1"] [data-k="scr-short"] button[data-scrmore]').count():
            break
        page.wait_for_timeout(100)
    note = page.locator('.party[data-party="1"] [data-k="scr-short"]')
    note.wait_for()
    text = note.inner_text()
    box = page.evaluate("""() => {const n=document.querySelector('[data-k="scr-short"]'),b=n.querySelector('button').getBoundingClientRect(),r=n.getBoundingClientRect();
      return {right:Math.max(b.right,r.right),left:Math.min(b.left,r.left),bw:b.width,bh:b.height,scroll:document.documentElement.scrollWidth,inner:innerWidth}}""")
    page.screenshot(path=os.path.join(ctx.shots, 'screen_stop_390.png'), full_page=False)
    page.click('[data-k="scr-short"] button[data-scrmore]')
    page.wait_for_function('() => SIMQ.screening && __busy().length>0', timeout=10000)
    page.wait_for_selector('#out [data-k="progress"] button[data-scrstop]')
    page.evaluate("() => {window.__aId=SIMQ.requestId}")
    # 누르고 있는 사이 1차가 끝나 2차로 넘어간다(진행 칸이 갱신됨) → 단추가 그대로라 클릭이 먹고, 2차 0팀에서 멈춘다
    press(page, '#out [data-k="progress"] button[data-scrstop]', "() => __finishAll()")
    a_sent = page.evaluate("() => ({sent:new Set(__sent(__aId).flatMap(p=>p.req.teams.map(t=>t.key))).size,runs:[...new Set(__sent(__aId).map(p=>p.req.n_runs))]})")
    mid = page.evaluate("""() => {const st=cur[$('stage').value],sc=SIMQ.scr[scrKey(st,1)];
      return {done:sc.done,short:sc.short,seen:Object.keys(sc.res).length,up:(sc.up||[]).length,r2:Object.keys(sc.res2).length,order:sc.order.length,err:SIMQ.err}}""")
    for _ in range(40):
        page.evaluate('() => __finishAll()')
        if page.locator('.party[data-party="1"] [data-k="scr-short"] button[data-scrmore]').count():
            break
        page.wait_for_timeout(100)
    text2 = page.locator('.party[data-party="1"] [data-k="scr-short"]').inner_text()
    page.click('[data-k="scr-short"] button[data-scrmore]')
    page.wait_for_function('() => SIMQ.screening && __busy().length>0', timeout=10000)
    more = page.evaluate("""() => {const st=cur[$('stage').value],sc=SIMQ.scr[scrKey(st,1)],id=SIMQ.requestId;
      __finishAll();const b={sent:new Set(__sent(id).flatMap(p=>p.req.teams.map(t=>t.key))).size,runs:[...new Set(__sent(id).map(p=>p.req.n_runs))],
        merge:__sent(id).every(p=>p.req.teams.every(t=>t.options.run_offset===8&&t.options.merge_raw==='[]'))};
      return {b,done:sc.done,short:sc.short,seen:Object.keys(sc.res).length,up:Object.keys(sc.res2).length,total:sc.total}}""")
    more['a'] = a_sent
    for _ in range(40):
        page.evaluate('() => __finishAll()')
        if page.evaluate("""() => SIMQ.busy===null && !!document.querySelector('.party[data-party="1"] .qbox') && !document.querySelector('[data-k="progress"]')"""):
            break
        page.wait_for_timeout(100)
    gone = page.locator('[data-k="scr-short"]').count() == 0 and page.locator('.party[data-party="1"] .qbox').count() == 1
    errs = list(ctx.errors)
    page.close()
    ok = (first['sent'] == 7 and first['total'] > 20 and first['runs'] == [8] and first['bar'] and first['eta']
          and '후보 거르는 중 7/%d' % first['total'] in first['state'] and first['stop'] == '지금까지 결과로 보기' and first['right'] <= first['inner']
          and stopped == {'done': True, 'short': True, 'order': 10, 'seen': 10, 'err': ''}
          and ('중간에 멈춰서 후보 10/%d팀만 확인했음' % first['total']) in text and '끝까지 확인' in text
          and mid == {'done': True, 'short': True, 'seen': first['total'], 'up': 20, 'r2': 0, 'order': first['total'], 'err': ''}
          and '중간에 멈춰서 상위 팀을 짧게만 확인했음' in text2
          and box['left'] >= 0 and box['right'] <= box['inner'] and box['scroll'] <= box['inner'] and box['bw'] > 40 and box['bh'] > 20
          and more['a']['sent'] == first['total'] - 10 and more['a']['runs'] == [8]
          and more['b']['sent'] == 20 and more['b']['runs'] == [24] and more['b']['merge']      # 2차 = 1차 8판 + 24판(1차 raw 를 되돌려 보냄)
          and more['done'] and not more['short'] and more['seen'] == more['total'] and more['up'] == 20 and gone and not errs)
    return ok, '진행 %s / 멈춤 %s / 안내 %r / 폭 %s / 2차 멈춤 %s %r / 끝까지 %s / 안내 사라짐 %s / 오류 %s' % (first, stopped, text, box, mid, text2, more, gone, errs[:2])


def test_screen_bundle_controls(browser, ctx):
    """Starting bundle progress preserves the live controls needed by the final redraw."""
    for width in (1280, 390):
        page = open_page(browser, ctx, query='?auto=0&pm=reco', info=SYNTH,
                         simauto='0', viewport={'width': width, 'height': 900}, wait=False)
        wait_myinfo(page)
        settle(page)
        page.evaluate("directNavigate('direct');directNavigate('reco')")
        state = page.evaluate('''() => {
          const input=$('assume-growth');input.checked=true;
          const hosted=$('out').contains(input);
          recoProgressPaint({owner:'reco-bundle',message:'예선 준비 중',progress:0,request:1});
          const preserved=$('assume-growth')===input && input.isConnected && input.checked;
          if(preserved)run(true);
          return {hosted,preserved,redrawn:preserved && $('assume-growth')===input && input.checked};
        }''')
        assert state == dict(hosted=True, preserved=True, redrawn=True), state
        assert not ctx.errors, ctx.errors
        page.close()
    return True, 'bundle progress and final redraw preserve the live growth checkbox at 1280/390px'


def test_sim_auto_and_override(browser, ctx):
    from auto_calculation import fake_setup, drain
    page = open_page(browser, ctx, info=SYNTH, simauto="0", manual_sim=False,
                     setup=fake_setup, wait=False)
    wait_myinfo(page)
    assert page.evaluate("localStorage.getItem('pn.simauto')==='0'&&simAutoOn()")
    assert page.locator('#sim-auto-off, [data-simauto], #gwen-quiet, #tab').count()==0
    assert '모의 전투 자동 실행 꺼짐' not in page.locator('#option-chips').inner_text()
    page.wait_for_function('autoJobs.length>0')
    drain(page)
    assert page.locator('.party[data-party="1"] .qsim').count()>0
    titles=page.locator('.party[data-party="1"] .mi-verdict .ux-help[data-help]').evaluate_all('(xs)=>xs.map(e=>e.dataset.help)')
    assert titles and all('95%' in t for t in titles), titles
    page.select_option('#stage', index=2)
    page.wait_for_function('autoJobs.some(j=>!j.finished&&!j.worker.stopped)')
    drain(page)
    assert page.locator('.party[data-party="1"] .qsim').count()>0
    page.reload();wait_myinfo(page)
    page.wait_for_function('autoJobs.length>0')
    assert page.evaluate('simAutoOn()')
    page.click('[data-simcancel]')
    assert page.locator('[data-sim]').count()>0, 'retry action missing after cancellation'
    page.locator('[data-sim]').first.click()
    page.wait_for_function('autoJobs.some(j=>!j.worker.stopped)')
    drain(page)
    assert not ctx.errors, ctx.errors
    page.close()
    return True, 'legacy off ignored; auto runs across stages/reload; cancel/retry retained; removed controls absent'


def test_request_diagnostics(browser, ctx):
    """실제 닫힌 서버 요청으로 ERR_CONNECTION_REFUSED URL 수집을 검증한다."""
    diagnostic = Ctx(ctx.base, ctx.shots)
    page = browser.new_page()
    attach(page, diagnostic)
    page.goto(ctx.base + '/index.html')     # (.md 는 새 Chromium 에서 «다운로드 시작»으로 이동이 실패함 — 출처만 필요)
    with test_server() as closed:
        url = closed + '/intentionally-closed-server'
    page.evaluate('url => fetch(url).catch(() => null)', url)
    assert any(url in line and 'ERR_CONNECTION_REFUSED' in line for line in diagnostic.network), diagnostic.network
    assert any(url in line and 'ERR_CONNECTION_REFUSED' in line for line in diagnostic.errors), diagnostic.errors
    assert not diagnostic.requests, diagnostic.requests
    page.close()
    return True, '실제 연결 거부의 URL·요청 종류·오류 수집'


def test_load_no_errors(browser, ctx):
    """내 정보가 있으면 처음 열 때 콘솔 오류 0, 추천 카드(1안+차선)와 상세 카드 4장, 옛 사전 계산 파일(data/sim)을 부르지 않음"""
    ctx.errors.clear()
    reqs = []
    page = open_page(browser, ctx, setup=lambda pg: pg.on("request", lambda r: reqs.append(r.url)))
    n = len(quick_rows(page))
    cards = page.locator('.party[data-party="1"] .rowcards .gc').count()
    old = [u for u in reqs if "/data/sim/" in u]      # growth.json 은 이제 내 정보 계산에 쓴다
    errs = list(ctx.errors)
    page.close()
    return n >= 2 and cards == 4 and not old and not errs, "추천 %d안, 카드 %d, 옛 결과 요청 %d, 오류 %s" % (n, cards, len(old), errs[:2])


def test_mobile_layout(browser, ctx):
    """390x844: 가로 스크롤 없음, 상세 카드 4장이 2열(기존 순서), 추천 줄이 화면 안"""
    page = open_page(browser, ctx, viewport={"width": 390, "height": 844})
    choose(page, "코스모 게이트", "길레 2단계")
    sw = page.evaluate("() => [document.documentElement.scrollWidth, window.innerWidth]")
    cards = page.evaluate("""() => [...document.querySelectorAll('.party[data-party="1"] .rowcards .gc')].map(g => {
        const r = g.querySelector('.card').getBoundingClientRect(); return [g.dataset.key, Math.round(r.top), Math.round(r.left)] })""")
    qw = page.evaluate("""() => Math.max(...[...document.querySelectorAll('.qbox .qrow')].map(e => e.getBoundingClientRect().right))""")
    page.screenshot(path=os.path.join(ctx.shots, "mobile_cosmo_gille2.png"), full_page=True)
    page.close()
    same_row = len(cards) == 4 and cards[0][1] == cards[1][1] < cards[2][1] == cards[3][1] and cards[0][2] == cards[2][2] < cards[1][2] == cards[3][2]
    ok = sw[0] <= sw[1] and len(cards) == 4 and same_row and qw <= sw[1] + 1
    return ok, "폭 %s, 카드 %s 2열 %s, 추천 줄 오른쪽 끝 %.0f" % (sw, [c[0] for c in cards], same_row, qw)


def test_manual_mode(browser, ctx):
    """수동 모드는 없다(11/14 제거, 오토 기준): 전환 UI·수동 스킬 순서가 없고, 옛 수동 링크(?mode=manual·?m=manual)와 옛 저장값(pn.mode=manual)으로 열어도
    깨지지 않고 오토로 계산한다 — 요청에 mode 없음, 결과에 수동 값 없음, 판정은 «오토 전투». 링크의 나머지 조건(재점화 등)은 그대로 복원."""
    ctx.errors.clear()
    page = open_page(browser, ctx, "?mode=manual&m=manual&rk=3", setup=lambda pg: pg.add_init_script("try{localStorage.setItem('pn.mode','\"manual\"')}catch(e){}"))
    choose(page, "작전 (일반)", "SECTOR 1-3")
    stored = page.evaluate("() => localStorage.getItem('pn.mode')")
    ui = page.evaluate("""() => ({radio:document.querySelectorAll('input[name="mode"],#m-manual,#m-auto,#mode-controls').length,
      seq:document.querySelectorAll('.manual-details,.seq,.sgrid').length,mode:typeof MODE,setMode:typeof setMode,share:'m' in SHARE,rk:$('rk').value,
      text:/수동/.test(document.body.innerText)})""")
    page.evaluate("""() => {window.__reqs=[];const W=window.Worker;window.Worker=class extends W{postMessage(m,...a){if(m&&m.type==='run')__reqs.push(m);return super.postMessage(m,...a)}}}""")
    page.click('.party[data-party="1"] button[data-sim="1"]')
    wait_sim_done(page)
    page.wait_for_timeout(300)
    after = page.evaluate("""() => {const st=cur[$('stage').value],rs=LASTQ[1].rows.map(t=>SIMQ.res[simSig(st,t)]);
      return {n:rs.length,man:rs.some(r=>!r||'man' in r),mode:__reqs.some(m=>'mode' in m),reqs:__reqs.length,sig:JSON.parse(simSig(st,LASTQ[1].rows[0]))[5],
        verdict:document.querySelector('.party[data-party="1"] .mi-verdict .verdict-meta').innerText,chips:document.getElementById('option-chips').innerText,
        man1:document.querySelectorAll('.qsim[data-man]').length,seq:document.querySelectorAll('.manual-details,.seq').length,text:/수동/.test(document.getElementById('out').innerText),
        url:location.search,rekindle:simOpt('op').rekindle}}""")
    page.screenshot(path=os.path.join(ctx.shots, "desktop_no_manual.png"), full_page=True)
    errs = list(ctx.errors)
    page.evaluate("() => { localStorage.removeItem('pn.mode'); localStorage.removeItem('pn.simauto') }")
    page.close()
    ok = (ui == {'radio': 0, 'seq': 0, 'mode': 'undefined', 'setMode': 'undefined', 'share': False, 'rk': '3', 'text': False} and stored == '"manual"'
          and after['n'] >= 1 and not after['man'] and not after['mode'] and after['reqs'] > 0 and after['sig'] == 'auto' and '오토 전투' in after['verdict']
          and '수동' not in after['chips'] and after['man1'] == 0 and after['seq'] == 0 and not after['text'] and after['rekindle'] == 3 and not errs)
    return ok, "전환 UI·상태 %s / 시뮬 뒤 %s / 오류 %s" % (ui, after, errs[:2])


def test_cosmo_joint(browser, ctx):
    """코스모(2파티): 파티 1·2가 겹치지 않고, 함께 고른 표시, 두 파티 모두 추천 카드"""
    page = open_page(browser, ctx)
    choose(page, "코스모 게이트", "길레 2단계")
    t1 = page.get_attribute('.party[data-party="1"]', "data-team")
    t2 = page.get_attribute('.party[data-party="2"]', "data-team")
    note = page.inner_text('.party[data-party="1"] .party-label')
    r2 = len(quick_rows(page, 2))
    # 시뮬(자동 확인으로 파티 1 -> 2)이 끝나 순서가 바뀐 뒤에도 두 파티가 겹치지 않아야 함(codex 3차 차단 2)
    page.click('.party[data-party="1"] button[data-sim="1"]')
    wait_sim_done(page, (1, 2), timeout=900000)
    page.wait_for_timeout(300)
    u1 = page.get_attribute('.party[data-party="1"]', "data-team")
    u2 = page.get_attribute('.party[data-party="2"]', "data-team")
    page.evaluate("() => localStorage.removeItem('pn.simauto')")
    page.close()
    disjoint = bool(t1 and t2) and not (set(t1.split(",")) & set(t2.split(",")))
    after = bool(u1 and u2) and not (set(u1.split(",")) & set(u2.split(",")))
    return disjoint and after and "파티 1" in note and r2 >= 1, "파티1 %s / 파티2 %s 겹침 없음 %s, 시뮬 뒤 %s / %s 겹침 없음 %s, 파티 표시 %s" % (
        t1, t2, disjoint, u1, u2, after, "파티 1" in note)


def test_rekindle_ui(browser, ctx):
    """작전 재점화 버프: 고르면 머리말에 「재점화 N단계」, 빠른 계산 순위엔 반영 안 함(11/13), 시뮬 옵션 rekindle, 다른 콘텐츠엔 안 붙음"""
    ctx.errors.clear()
    page = open_page(browser, ctx)
    choose(page, "작전 (일반)", "36-36")
    h0 = page.inner_text('#option-chips')
    page.evaluate("() => { document.getElementById('optbox').open = true }")
    page.select_option("#rk", "3")
    settle(page)
    h1 = page.inner_text('#option-chips')
    opt = page.evaluate("() => simOpt('op')")
    cz = page.evaluate("() => simOpt('cosmo')")
    saved = page.evaluate("() => localStorage.getItem('pn.rk')")
    page.select_option("#rk", "0")
    settle(page)
    errs = list(ctx.errors)
    page.close()
    ok = ("재점화" not in h0 and "재점화 3단계" in h1 and opt.get("rekindle") == 3 and "rekindle" not in cz
          and saved == '"3"' and not errs)
    return ok, "전 %s / 후 %s / 시뮬 옵션 %s / 코스모 %s / 저장 %s / 오류 %s" % ("재점화" in h0, "재점화 3단계" in h1, opt.get("rekindle"), cz.get("rekindle"), saved, errs[:2])


def test_break_skill_select(browser, ctx):
    """390px 선택·추천·저장·보유 해제·팀별 요청·이전 요청 무시. Worker만 가로채며 실제 엔진은 별도 시험."""
    page = open_page(browser, ctx, viewport={'width': 390, 'height': 844})
    page.click('.party[data-party="1"] .score-details > summary')
    sel = '.party[data-party="1"] .bsel'
    default = page.eval_on_selector(sel, "s => ({value:s.value, recommended:s.selectedOptions[0].textContent.includes('추천'), key:s.dataset.bkey})")
    chosen = page.eval_on_selector(sel, "s => [...s.options].find(o => o.value && o.value !== s.value).value")
    page.select_option(sel, chosen)
    settle(page)
    saved = page.evaluate("k => JSON.parse(localStorage.getItem('pn.brksel.v1'))[k]", default['key'])
    page.reload()
    wait_myinfo(page)
    page.click('.party[data-party="1"] .score-details > summary')
    page.wait_for_selector(sel)
    settle(page)
    restored = page.input_value(sel)
    fit = page.eval_on_selector(sel, "s => s.getBoundingClientRect().right <= innerWidth && parseFloat(getComputedStyle(s).fontSize) >= 16")
    page.evaluate("""() => {
      SIMQ.auto=false; window.__bw=[];
      window.Worker=class {constructor(){window.__bw.push(this)} postMessage(req){this.req=req} terminate(){this.stopped=true}};
    }""")
    page.click('button[data-sim="1"]')
    req = page.evaluate("() => SIMQ.lastReq.req")       # 보낼 전체 목록(작업자에는 팀마다 따로 간다)
    team_key = default['key'].split('|', 1)[1]
    team = next(t for t in req['teams'] if t['key'] == team_key)
    options_ok = team['options']['break_skill'] == {'name': chosen, 'level': 5} and all('break_skill' in t['options'] for t in req['teams'])
    # 실행 중 선택 변경 후 이전 worker의 지연된 결과를 직접 배달해도 캐시에 넣지 않는다.
    # 시뮬 중에는 진행 화면만 보이므로 자동 확인을 끄고 다시 그려 결과 카드(.bsel)를 띄운다.
    page.evaluate("() => {SIMQ.auto=false; run(true)}")
    page.click('.party[data-party="1"] .score-details > summary')
    page.select_option(sel, '')
    stale = page.evaluate("""() => {const w=window.__bw[0],before=Object.keys(SIMQ.res).length;
      w.onmessage({data:{type:'team',id:w.req.id,key:w.req.teams[0].key,result:{clear:1}}});
      return w.stopped && Object.keys(SIMQ.res).length===before} """)
    page.click('button[data-sim="1"]')
    none_req = page.evaluate("() => SIMQ.lastReq.req")
    none_ok = next(t for t in none_req['teams'] if t['key'] == team_key)['options']['break_skill'] is None
    # 그 팀을 맡은 작업자가 결과를 낸다(작업자가 모자라 아직 못 받았으면 앞 팀들을 먼저 끝낸다)
    page.evaluate("""key => {SIMQ.auto=false;const live=()=>window.__bw.filter(w=>!w.stopped&&w._job!=null);
      for(let g=0;g<20&&!live().some(w=>w.req.teams[0].key===key);g++){const o=live()[0],r=o.req;
        o.onmessage({data:{type:'team',id:r.id,job:r.job,key:r.teams[0].key,result:{clear:0.4,ci:[0.3,0.5],n:100,bs:{name:null,uses:0,dmg:0,supported:false}}}});o.onmessage({data:{type:'done',id:r.id,job:r.job}})}
      const w=live().find(w=>w.req.teams[0].key===key);w.onmessage({data:{type:'team',id:w.req.id,job:w.req.job,key,
      result:{clear:0.5,ci:[0.4,0.6],n:100,bs:{name:null,uses:0,dmg:0,supported:false}}}});run(true)}""", team_key)
    if not page.locator('.party[data-party="1"] .score-details').evaluate('e => e.open'):
        page.click('.party[data-party="1"] .score-details > summary')
    page.locator('.party[data-party="1"] .break-extra summary').click()
    chip = page.locator('.party[data-party="1"] .break-extra .bschip').is_visible()
    page.select_option(sel, chosen)
    page.evaluate("""name => {const x=[...document.querySelectorAll('#brk input')].find(x=>x.dataset.b===name);
      x.checked=false;x.dispatchEvent(new Event('change',{bubbles:true}))}""", chosen)
    settle(page)
    invalidated = page.evaluate("k => !(k in JSON.parse(localStorage.getItem('pn.brksel.v1')))", default['key'])
    removed = page.eval_on_selector(sel, "(s,n) => ![...s.options].some(o=>o.value===n)", chosen)
    page.close()
    ok = default['recommended'] and saved == chosen and restored == chosen and fit and options_ok and stale and none_ok and chip and invalidated and removed
    return ok, '추천 %s, 저장/복원 %s, 390px %s, 팀 옵션 %s, 이전 요청 무시 %s, 미장착 %s, 칩 %s, 보유 해제 %s' % (
        default['recommended'], saved == restored == chosen, fit, options_ok, stale, none_ok, chip, invalidated and removed)


def test_break_skill_compare(browser, ctx):
    """실제 Worker 10판 비교: 미지원 제외, 캐시 장착/재비교, 390px 가로 넘침 없음."""
    ctx.errors.clear()
    page = open_page(browser, ctx, viewport={'width': 390, 'height': 844})
    choose(page, '작전 (일반)', 'SECTOR 1-3')
    card = '.party[data-party="1"]'
    page.click(card + ' .score-details > summary')
    before = page.locator(card + ' .bcompare').count()
    setup = page.evaluate('''() => {
      SIMQ.auto=false; window.PN_SIMQ.n=10; window.__breakRequests=[];
      const NativeWorker=window.Worker;
      window.Worker=class extends NativeWorker {
        postMessage(req,...args) {if(req.type==='run') window.__breakRequests.push(req);return super.postMessage(req,...args)}
      };
      const key=document.querySelector('.party[data-party="1"]').dataset.team;
      const t=LASTQ[1].rows.find(t=>ckey(t.combo)===key);
      return {key, party:simParty(t), owned:breakOwned(), supported:CFG.breakSupported};
    }''')
    # 브레이크 선택칸은 접힌 「더 보기」 밖, 카드 바로 아래에 보여야 함(11/13 제보: 접힘 속에 숨어 안 보였음)
    assert page.locator(card + ' .bbar').is_visible() and page.locator(card + ' .score-details .bbar').count() == 0
    page.click(card + ' button[data-bcompare]')
    page.wait_for_selector(card + ' .bcompare .bcrow')
    progress = page.locator(card + ' .bcompare button[data-simcancel]').count()
    page.wait_for_function('''() => !window.PN_SIMQ.busy &&
      [...document.querySelectorAll('.party[data-party="1"] .bcrow')].every(r=>!r.textContent.includes('대기'))''', timeout=300000)
    rows = page.locator(card + ' .bcrow').count()
    requests = page.evaluate('() => window.__breakRequests')
    expected = [None] + [n for n in setup['owned'] if n in setup['supported']]
    # 팀마다 요청 하나(대기열): 작업 번호 순으로 모으면 보낸 순서
    sent_teams = [t for r in sorted(requests, key=lambda r: r['job']) for t in r['teams']]
    actual = [t['options']['break_skill']['name'] if t['options']['break_skill'] else None for t in sent_teams]
    unsupported = page.locator(card + ' .bcrow', has_text='미지원').count()
    names = page.eval_on_selector_all(card + ' .bcrow', 'els => els.map(e=>e.dataset.bname)')
    chosen = page.eval_on_selector(card + ' .bsel', '(s,names) => names.find(n=>n && n!==s.value)', expected)
    page.locator(card + ' .bcrow').filter(has=page.locator('button[data-bequip="' + chosen + '"]')).get_by_role('button', name='장착', exact=True).click()
    settle(page)
    selected = page.input_value(card + ' .bsel')
    cache = page.evaluate('''() => {
      const el=document.querySelector('.party[data-party="1"]'),s=el.querySelector('.bsel');
      const t=LASTQ[1].rows.find(t=>ckey(t.combo)===el.dataset.team),r=SIMQ.res[simSig(cur[$('stage').value],t)];
      return !!r && r.bs.name===s.value && JSON.parse(localStorage.getItem('pn.brksel.v1'))[s.dataset.bkey]===s.value;
    }''')
    page.click(card + ' button[data-bcompare]')
    settle(page)
    count = page.evaluate('() => window.__breakRequests.length')
    bounds = page.evaluate('''() => ({sw:document.documentElement.scrollWidth, iw:innerWidth,
      right:Math.max(...[...document.querySelectorAll('.bbar,.bcompare,.bcrow')].map(e=>e.getBoundingClientRect().right))})''')
    page.screenshot(path=os.path.join(ctx.shots, 'mobile_break_compare.png'), full_page=True)
    errs = list(ctx.errors)
    page.close()
    ok = (before == 0 and progress == 1 and rows == len(setup['owned']) + 1 and names == [''] + setup['owned']
          and actual == expected and unsupported == len(setup['owned']) + 1 - len(expected)
          and all(len(r['teams']) == 1 for r in requests) and all(t['party'] == setup['party'] for t in sent_teams)
          and selected == chosen and cache and count == len(expected)      # 다시 눌러도 새 요청 없음(캐시)
          and bounds['sw'] <= bounds['iw'] and bounds['right'] <= bounds['iw'] and not errs)
    return ok, '목록 %d/%d, 실행 %d(미지원 %d), 캐시 장착 %s, 요청 %d, 390px %s, 오류 %s' % (
        rows, len(setup['owned']) + 1, len(actual), unsupported, selected == chosen and cache, count, bounds, errs[:2])


def test_break_compare_cancel_after_team_change(browser, ctx):
    """비교 도중 1안 팀이 바뀌어 비교 목록이 사라져도 취소가 보이고 동작해야 한다(멈춘 busy 회귀)."""
    ctx.errors.clear()
    page = open_page(browser, ctx)
    choose(page, '작전 (일반)', 'SECTOR 1-3')
    card = '.party[data-party="1"]'
    page.click(card + ' .score-details > summary')
    page.evaluate('() => {SIMQ.auto=false; window.PN_SIMQ.n=400}')
    page.click(card + ' button[data-bcompare]')
    page.wait_for_selector(card + ' [data-k="breakstate"]')
    other = page.evaluate('''() => {const cur=document.querySelector('.party[data-party="1"]').dataset.team;
      const b=[...document.querySelectorAll('button[data-pick="1"]')].find(b=>b.dataset.key!==cur);if(!b)return null;b.click();return b.dataset.key}''')
    settle(page)
    state = page.evaluate('''() => ({busy:window.PN_SIMQ.busy, list:!!document.querySelector('.party[data-party="1"] .bcompare'),
      cancel:document.querySelectorAll('.party[data-party="1"] [data-simcancel]').length})''')
    if state['cancel']:
        page.click(card + ' [data-simcancel]')
        settle(page)
    after = page.evaluate('() => window.PN_SIMQ.busy')
    errs = list(ctx.errors)
    page.close()
    ok = other is not None and state['busy'] == 1 and not state['list'] and state['cancel'] == 1 and after is None and not errs
    return ok, '다른 팀 %s, 바뀐 뒤 %s, 취소 뒤 busy %s, 오류 %s' % (other is not None, state, after, errs[:2])

def gimmick_slot_audit(page):
    """화면의 전체 슬롯 담당을 페이지 데이터·현재 편성·기존 gimTeam 판정과 대조."""
    return page.evaluate('''() => {
      const errors = []; let checked = 0, compared = 0;
      for (const party of document.querySelectorAll('.party[data-team]')) {
        const team = party.dataset.team.split(',').map(key => ({s:BYKEY[key]}));
        const report = gimTeam(team)[1];
        for (const row of party.querySelectorAll('.gimrow[data-code]')) {
          const rule = D.grules[row.dataset.code], slots = rule?.slots || [];
          const shown = [...row.querySelectorAll('.gimslot')];
          if (shown.length !== slots.length) errors.push(row.dataset.code + ': 슬롯 수');
          slots.forEach((slot, i) => {
            checked++;
            const el = shown[i];
            if (!el) return;
            const expected = team.filter(x => (x.s.gt || []).some(t => slot.tags_any.includes(t)));
            const actual = [...el.querySelectorAll('[data-savior]')].map(e => e.dataset.savior);
            // 쉬운 말 개편: 한 줄 = .gimfix(대처 이름 + 구원자 칩 또는 「대처할 구원자 없음」)
            const names = [...el.querySelectorAll('.gimwho')].map(e => e.textContent);
            if (el.dataset.slot !== String(i) || !el.classList.contains(actual.length ? 'ok' : 'none') ||
                !el.querySelector('.fixname')?.textContent ||
                (actual.length ? JSON.stringify(names) !== JSON.stringify(actual.map(key => BYKEY[key]?.name || key))
                               : !el.querySelector('.nobody')) ||
                JSON.stringify([...actual].sort()) !== JSON.stringify(expected.map(x => x.s.key).sort()))
              errors.push(row.dataset.code + '/' + slot.name + ': 담당 불일치');
            const old = report.find(r => r[0] === rule.name && r[1] === slot.name);
            if (old) {
              compared++;
              if (Boolean(old[2]) !== (actual.length > 0)) errors.push(slot.name + ': gimTeam 불일치');
            }
          });
        }
      }
      return {checked, compared, errors};
    }''')


def test_gimmick_slot_owned(browser, ctx):
    """5-10: DISPEL 없는 4명만 보유하면 강화 해제 없음, 별도 폭딜 슬롯에 리디아."""
    keep = ["lydia-moon-caster", "gwen", "asherah-voyager", "smile"]
    # 보유 = 내 정보 보유 전원 − 「추천」 토글로 뺀 구원자(pn.excl)
    page = open_page(browser, ctx, excl=[k for k in roster_keys() if k not in keep])
    choose(page, "작전 (일반)", "SECTOR 5-10")
    team = page.get_attribute('.party[data-party="1"]', "data-team").split(",")
    row = page.locator('.party[data-party="1"] .gimrow[data-code="SELF_BUFF_DEPENDENT"]')
    text = row.text_content()
    no_dispel = page.evaluate("keys => keys.every(k => !BYKEY[k].gt.includes('DISPEL'))", keep)
    audit = gimmick_slot_audit(page)
    fixes = row.locator(".gimfix")
    dispel_line, dealer_line = fixes.nth(0), fixes.nth(1)
    dispel_txt, dealer_txt = dispel_line.text_content(), dealer_line.text_content()
    dispel_nobody, dealer_nobody = dispel_line.locator(".nobody").count(), dealer_line.locator(".nobody").count()
    dispel_none = dispel_line.evaluate("e => e.classList.contains('none')")
    page.close()
    ok = (set(team) == set(keep) and no_dispel
          and "적 버프 지우기" in dispel_txt and dispel_nobody == 1
          and dispel_none
          and "리디아" in dealer_txt and dealer_nobody == 0
          and audit["checked"] > 0 and audit["compared"] > 0 and not audit["errors"])
    return ok, "5-10 %s / 슬롯 대조 %s" % (text, audit)


def test_gimmick_avoid(browser, ctx):
    """실제 스테이지/가상 보유 4명: 불리한 2명의 이유·추정·점수 배지, 접기·조건 변경."""
    keep = ['smile', 'gwen', 'bell', 'asherah-voyager']
    for width in (1280, 390):
        page = open_page(browser, ctx, viewport={'width': width, 'height': 900},
                         excl=[k for k in roster_keys() if k not in keep])
        assert page.locator('.gimavoid').count() == 0  # 1-1: 기피 태그 없음
        choose(page, '작전 (일반)', 'SECTOR 1-2')
        page.click('.party[data-party="1"] .score-details > summary')
        box = page.locator('.party[data-party="1"] .gimavoid')
        assert box.locator('summary').inner_text().startswith('이 스테이지에서 불리한 구원자 2명')
        assert not box.evaluate('e => e.open')
        box.locator('summary').click()
        assert set(box.locator('li[data-savior]').evaluate_all('els => els.map(e=>e.dataset.savior)')) == {'smile', 'gwen'}
        for key in ('smile', 'gwen'):
            row = box.locator('li[data-savior="%s"]' % key)
            assert row.is_visible()
            assert page.evaluate('k => BYKEY[k].name', key) in row.inner_text()
            why = row.locator('.avoidwhy').first
            assert '연타형' in why.inner_text()
            assert page.evaluate('() => D.plain.avoid.MULTIHIT.why') in why.inner_text()
            assert why.locator('[data-confidence="estimated"]').get_attribute('data-help').find('추정') >= 0
            assert why.locator('[data-score-applied="true"]').get_attribute('data-help').find('감점') >= 0
        assert page.evaluate('() => document.documentElement.scrollWidth <= innerWidth + 1')
        box.locator('summary').click()
        assert not box.locator('li').first.is_visible()
        choose(page, '작전 (일반)', 'SECTOR 1-1')
        assert page.locator('.gimavoid').count() == 0
        page.close()
    assert not ctx.errors, ctx.errors
    return True, '1280/390px: 불리한 2명·이유·추정/점수 배지·접기·조건 변경'


def test_boss_gimmick_mobile(browser, ctx):
    """37-3: 슬롯별 태그·담당 대조, 큰 보스전 경고(1-1 에는 없음), 모바일 배치·더 보기, 수동 모드 흔적 없음."""
    page = open_page(browser, ctx, viewport={"width": 390, "height": 844})
    no_big = page.locator('#out [data-k="bigboss"]').count()
    choose(page, "작전 (일반)", "37-3")
    big = page.locator('#out [data-k="bigboss"]').count()
    big_txt = page.locator('#out [data-k="bigboss"]').text_content() if big else ""
    page.click('.party[data-party="1"] .score-details > summary')
    box = page.locator('.party[data-party="1"] .gimbox')
    lines = box.locator(".gimlist > .gimrow")
    n = lines.count()
    txt = box.text_content()
    severities = lines.evaluate_all("els => els.map(e => +e.dataset.severity)")
    all_n = box.locator(".gimrow").count()
    folded = not box.evaluate("e => e.open")
    assert box.locator(".gimrow:visible").count() == 0
    box.locator("summary").click()
    expanded_n = box.locator(".gimrow:visible").count()
    audit = gimmick_slot_audit(page)
    layout = page.evaluate('''() => {
      const cards = [...document.querySelectorAll('.party[data-party="1"] .card')].map(e => e.getBoundingClientRect());
      // 옛 「내 구원자」 고정 버튼(#dbtn)이 얼굴을 가리던 검사는 버튼이 없어져 「없음」 확인으로 바꿈
      return {sw:document.documentElement.scrollWidth, iw:innerWidth,
        cards:cards.length, same:cards.length===4&&cards[0].top===cards[1].top&&cards[2].top===cards[3].top&&cards[2].top>cards[0].top,
        clear:!document.querySelector('#dbtn')};
    }''')
    # 수동 모드는 없다(11/14 제거): 수동 스킬 순서 칸·전환 단추가 없음
    manual_ok = page.locator('.manual-details, #m-manual, input[name="mode"]').count() == 0
    page.close()
    ok = (n >= 3 and "보스" in txt and "(추정)" not in txt
          and ("대응 미확인" not in txt and "대처" in txt)
          and severities == sorted(severities, reverse=True) and folded and expanded_n == all_n
          and audit["checked"] > 0 and audit["compared"] > 0 and not audit["errors"] and manual_ok
          and layout["sw"] <= layout["iw"] and layout["cards"] == 4 and layout["same"] and layout["clear"]
          and no_big == 0 and big == 1 and "큰 보스전" in big_txt)
    return ok, "기믹 %d/%d줄, 심각도 %s, 더 보기 %s, 모바일 %s, 슬롯 %s, 수동 UI 없음 %s, 큰 보스 경고 1-1 %d / 37-3 %d" % (
        n, all_n, severities, expanded_n == all_n, layout, audit, manual_ok, no_big, big)


def import_synthetic(page, path=SYNTH):
    """내 정보 불러오기 팝업(헤더 #mi-open-import → #mi-file → #dclose)으로 파일을 올린다"""
    page.click('#tab-info')
    page.click('#mi-open-import')
    page.wait_for_selector('#drawer.open')
    page.set_input_files('#mi-file', path)
    page.wait_for_function('n => MI.growth && MI.info && MI.info.units.length === n && !MI.pending', arg=len(load_json(path)['units']))
    page.click('#dclose')
    page.click('#tab-reco')
    settle(page)


# test_myinfo_legacy_power 삭제: 옛 저장값(pn.pow·pn.pw·육성 배율)을 「내 전투력」 모드로 옮기던 기능이 없어졌다.
# 옛 링크의 g/p 는 무시한다(test_myinfo_required·test_share_link 에서 확인).


def test_myinfo_required(browser, ctx):
    """내 정보 없음: ?auto=1 이어도 계산하지 않고 안내 카드(data-k=miguide), 안내 버튼·헤더 #mi-open-import 로 불러오기 팝업, 옛 링크 g/p 무시"""
    ctx.errors.clear()
    page = open_page(browser, ctx, "?g=0.8&p=123456&c=op", info=None, wait=False)
    settle(page)
    guide = page.locator('#out [data-k="miguide"]').count()
    state = page.evaluate('''() => ({rows:document.querySelectorAll('#out .qrow[data-key]').length, lastq:Object.keys(LASTQ).length,
      busy:SIMQ.busy, worker:SIMQ.w, grow:$('grow').value, pow:$('mypow').value, old:!!SHARE.oldGrow, chip:$('mi-chip').textContent,
      dbtn:!!document.querySelector('#dbtn'), own:document.querySelectorAll('#own input:checked').length})''')
    page.click('#out button[data-miopen="1"]')
    box = page.locator('.mi-import-guide')
    assert box.locator('ol > li').count() == 6
    assert box.locator('ol > li > .mi-step-title').all_inner_texts() == ['게임 끄기', 'PowerShell 열기', '명령 붙여넣기', '관리자 확인', '게임 실행', '자동 반영']
    assert box.locator('#mi-copy').count() == 1
    assert box.evaluate('(box) => box.firstElementChild.contains(document.getElementById("mi-copy"))')
    assert not page.locator('#mi-cmd').is_visible()
    assert all(page.locator('#' + key).is_hidden() for key in ('share-link', 'mi-view', 'mi-clear'))
    assert '⚠ 게임이 켜져 있다면 먼저 완전히 종료' in box.inner_text()
    assert page.locator('header.site-head #mi-open-import').count() == 1 and page.locator('#mi-panel #mi-open-import').count() == 0
    assert '사이트가 자동으로 열리며 반영' in page.inner_text('.mihow')
    assert page.locator('#dclose').bounding_box()['height'] >= 39.9
    for width in (1280, 360):
        page.set_viewport_size({'width': width, 'height': 900})
        assert page.locator('#drawer').evaluate('(el) => el.scrollWidth <= el.clientWidth'), '불러오기 창 가로 넘침'
        assert box.evaluate('(el) => el.scrollWidth <= el.clientWidth'), '안내 박스 가로 넘침'
        assert box.evaluate('''(el) => {
          const s = getComputedStyle(el), warning = el.querySelector('.mi-import-warning');
          return parseFloat(s.borderLeftWidth) >= 3 && parseFloat(s.borderRadius) > 0
            && s.borderLeftColor === getComputedStyle(el.querySelector('li'), '::before').backgroundColor
            && getComputedStyle(el.querySelector('li'), '::before').borderRadius === '50%'
            && s.backgroundColor !== 'rgba(0, 0, 0, 0)' && getComputedStyle(warning).display === 'block'
            && getComputedStyle(warning).color !== s.color
            && getComputedStyle(el.querySelector('.mi-step-do')).display === 'block'
            && parseFloat(getComputedStyle(el.querySelector('.mi-import-fallback')).borderTopWidth) >= 1;
        }'''), '강조 테두리·배경·원형 번호·제목 아래 세부 줄·별도 주의 줄·대체 방법 구분선'
        page.screenshot(path=os.path.join(ctx.shots, 'import_%d.png' % width), full_page=True)
    page.set_viewport_size({'width': 1280, 'height': 900})
    opened = page.evaluate('() => document.querySelector("#drawer").classList.contains("open") && document.activeElement === $("dclose")')
    page.click('#dclose')
    closed = not page.evaluate('() => document.querySelector("#drawer").classList.contains("open")')
    page.click('#tab-info')
    page.click('#mi-open-import')
    reopened = page.evaluate('() => document.querySelector("#drawer").classList.contains("open")')
    page.keyboard.press('Escape')
    # 자동 계산 없이 불러오기 안내와 표준 육성 추천 버튼을 함께 보여 준다.
    page.goto(ctx.base + '/index.html')
    page.wait_for_function('() => window._ready')
    settle(page)
    guide2 = page.locator('#out [data-k="miguide"]').count() + page.locator('#out button[data-go]').count() * 10
    sw = page.evaluate('() => document.documentElement.scrollWidth <= innerWidth')
    errs = list(ctx.errors)
    page.close()
    ok = (guide == 1 and state['rows'] == 0 and state['lastq'] == 0 and state['busy'] is None and state['worker'] is None
          and state['grow'] != '0.8' and state['pow'] == '' and state['old'] and state['chip'] == ''
          and not state['dbtn'] and state['own'] == 0 and opened and closed and reopened and guide2 == 11 and sw and not errs)
    return ok, '안내 %d, 상태 %s, 팝업 열기 %s/닫기 %s/헤더 버튼 %s, 버튼 흐름 안내 %d, 오류 %s' % (guide, state, opened, closed, reopened, guide2, errs[:2])


def test_myinfo_import_clear(browser, ctx):
    """불러오기 팝업으로 파일 → 보유 반영(#own = 내 정보 8명)·내실·추천 칩·판정 「계산 전」·저장 복원·카드 격자·지우기·캐시 무효화."""
    ctx.errors.clear()
    page = open_page(browser, ctx, info=None, wait=False)
    requests = []
    page.on('request', lambda r: requests.append(r.url))
    import_synthetic(page)
    page.wait_for_selector('#out .party .qbox .qrow[data-key]')
    choose(page, '작전 (일반)', 'SECTOR 1-3')
    assert page.input_value('#grow') == 'myinfo'
    assert page.locator('#mi-send').is_visible()
    assert len([u for u in requests if '/data/growth.json' in u]) == 1
    keys = page.evaluate('() => MyInfoImport.mapOwned(MI.info, R).keys.sort()')
    own = page.evaluate("() => [...document.querySelectorAll('#own input:checked')].map(x => x.dataset.k).sort()")
    assert len(keys) == 8 and own == keys, (own, keys)
    assert '보유 8명' in page.inner_text('#mi-chip')
    assert page.evaluate('() => LASTQ[1].rows.every(t => t.keys.every(k => %s.includes(k)))' % json.dumps(keys))
    assert page.locator('.party[data-party="1"] .mi-member-power').count() == 4
    assert page.locator('.party[data-party="1"] .mi-member-star').count() == 4
    assert page.get_attribute('.party[data-party="1"] .mi-verdict','data-state') == 'pending'      # 계산 전에는 판정을 보이지 않는다
    assert '계산 전' in page.locator('.alternatives').inner_text()
    audit = page.evaluate('''() => {const t=LASTQ[1].rows[0];
      return {sum:t.keys.reduce((n,k)=>n+miProfile().results[k].power,0),actual:t.q.power,
        units:simParty(t).units.every(u=>u.stats_final && u.build==='none'),
        sig:simSig(cur[$('stage').value],t),hash:MI.hash,busy:SIMQ.busy}}''')
    assert audit['sum'] == audit['actual'] and audit['units'] and audit['hash'] in audit['sig'] and audit['busy'] is None, audit
    assert page.locator('.party[data-party="1"] [data-k="build-mismatch"]').count() == 1
    page.click('#tab-info')
    page.locator('.account-summary > summary').click()
    assert '보유 8명' in page.locator('#mi-meta').text_content() and '스타링크 Lv120' in page.locator('#mi-meta').text_content()
    assert '전술 공통 Lv20' in page.locator('#mi-meta').text_content() and page.get_attribute('#mi-saved', 'data-state') == 'saved'
    assert page.locator('#mi-list .mi-pick').count() == 8
    assert page.locator('#mi-list .mi-pick input[data-use]:checked').count() == 8
    assert '구원자별 레벨 없음' not in page.locator('#mi-meta').text_content()
    assert page.locator('#mi-list .mi-link').count() == 3
    assert page.locator('#mi-list [data-uid="1001"] .mi-level').inner_text() == 'Lv140'
    assert all(t == '스타링크 · 슬롯' for t in page.locator('#mi-list .mi-link').all_text_contents())
    pw = page.locator('#mi-list .mi-pw').all_text_contents()
    assert all('—' not in t for t in pw), pw
    vals = [int(t.strip().replace(',', '')) for t in pw]
    assert vals == sorted(vals, reverse=True), vals
    page.fill('#mi-q', '루나')
    assert page.locator('#mi-list .mi-pick').count() == 1
    page.fill('#mi-q', '')
    page.select_option('#mi-sort', 'name')
    page.screenshot(path=os.path.join(ctx.shots, 'myinfo_desktop.png'), full_page=True)
    page.reload()
    page.wait_for_function('() => window._ready && MI.growth && !MI.pending && LASTQ[1]?.rows[0]?.b.finals')
    assert page.input_value('#grow') == 'myinfo'
    assert page.evaluate("() => [...document.querySelectorAll('#own input:checked')].map(x => x.dataset.k).sort()") == keys
    page.evaluate('() => {SIMQ.res.stale={clear:1}; SIMQ.more.stale=9}')
    page.click('#tab-info')
    page.click('#mi-menu > summary')
    page.once('dialog', lambda d: d.accept())
    page.click('#mi-panel-clear')
    settle(page)
    assert page.evaluate('() => !LS.get("myinfo") && !MI.info && !Object.keys(SIMQ.res).length && !Object.keys(SIMQ.more).length')
    assert '불러온 정보 없음' in page.locator('#mi-meta').text_content()
    # 지우면 자동 실행 주소여도 표준 추천을 임의로 시작하지 않고 안내로 돌아간다.
    assert page.locator('#own input:checked').count() == 0
    page.click('#tab-reco')
    assert page.locator('#out [data-k="miguide"]').count() == 1 and page.locator('#out .qrow[data-key]').count() == 0
    assert page.get_attribute('#mi-chip', 'data-state') == 'empty'
    assert not ctx.errors, ctx.errors
    page.close()
    return True, '팝업 불러오기·보유 8명 반영·합산·최종 스탯·칩·계산 전·카드 격자·검색·저장 복원·지우기·캐시'


def test_myinfo_use_toggle(browser, ctx):
    """내 정보 탭 「추천」 토글을 끄면 EXCL·저장(pn.excl)·보유에서 빠지고 추천 후보에 안 나옴, 「모두 다시 넣기」로 복구"""
    ctx.errors.clear()
    page = open_page(browser, ctx, info=SYNTH)
    choose(page, '작전 (일반)', 'SECTOR 1-3')
    k = page.get_attribute('.party[data-party="1"]', 'data-team').split(',')[0]
    page.click('#tab-info')
    page.locator('#mi-list input[data-use="%s"]' % k).uncheck()
    settle(page)
    state = page.evaluate('''k => ({excl:[...EXCL], saved:JSON.parse(localStorage.getItem('pn.excl')),
      own:!!document.querySelector('#own input[data-k="'+k+'"]:checked'), n:document.querySelectorAll('#own input:checked').length,
      off:document.querySelectorAll('.mi-pick.off').length, btn:!!document.querySelector('#mi-excl button[data-exclclear]')})''', k)
    page.click('#tab-reco')
    settle(page)
    rows = quick_rows(page)
    team = page.get_attribute('.party[data-party="1"]', 'data-team').split(',')
    gone = all(k not in r[0].split(',') for r in rows) and k not in team
    gone_all = page.evaluate('k => LASTQ[1].all.every(t => !t.keys.includes(k))', k)
    chip = page.inner_text('#mi-chip')
    page.click('#tab-info')
    page.click('#mi-excl button[data-exclclear]')
    settle(page)
    back = page.evaluate('() => [EXCL.size, JSON.parse(localStorage.getItem("pn.excl")), document.querySelectorAll("#own input:checked").length, document.querySelectorAll(".mi-pick.off").length]')
    errs = list(ctx.errors)
    page.close()
    ok = (state == {'excl': [k], 'saved': [k], 'own': False, 'n': 7, 'off': 1, 'btn': True} and gone and gone_all
          and '제외 1명' in chip and back == [0, [], 8, 0] and not errs)
    return ok, '끈 구원자 %s, 상태 %s, 추천에서 빠짐 %s/전체 후보 %s, 칩 %s, 다시 넣기 %s, 오류 %s' % (k, state, gone, gone_all, chip, back, errs[:2])


def test_myinfo_rules_mobile(browser, ctx):
    """fixed200·미보유 혼합·미매핑 복귀·판정 「계산 전」·390px 내 정보/추천 카드."""
    ctx.errors.clear()
    page = open_page(browser, ctx, viewport={'width': 390, 'height': 844}, info=None, wait=False)
    import_synthetic(page)
    page.wait_for_selector('#out .party .qbox .qrow[data-key]')
    choose(page, '작전 (일반)', 'SECTOR 1-3')
    normal = page.evaluate('() => miProfile().results.luna.power')
    page.click('#tab-info')
    assert page.evaluate('() => document.documentElement.scrollWidth <= innerWidth')
    page.screenshot(path=os.path.join(ctx.shots, 'myinfo_mobile.png'), full_page=True)
    page.click('#tab-reco')
    choose(page, '코스모 게이트', '길레 2단계')
    assert page.evaluate('() => miProfile().rule') == 'fixed200'
    assert normal != page.evaluate('() => miProfile().results.luna.power')
    page.click('#tab-info')
    assert all(t == 'Lv200' for t in page.locator('#mi-list .mi-level').all_text_contents())
    assert page.locator('#mi-list .mi-link').count() == 0
    page.click('#tab-reco')
    assert 'Lv200 · 공명 10' in page.locator('.party[data-party="1"] .score-details').text_content()
    assert page.evaluate('() => document.documentElement.scrollWidth <= innerWidth')
    page.screenshot(path=os.path.join(ctx.shots, 'myinfo_reco_mobile.png'), full_page=True)
    choose(page, '플래시 포인트', '매니저 그레고리 Ⅰ')
    assert page.evaluate('() => miProfile().rule') == 'fixed200'
    choose(page, '작전 (일반)', 'SECTOR 15-3')
    # 계산 전에는 근사 판정(오토 가능/어려움·부족 전투력)을 보이지 않는다 — 시뮬 클리어 50% 미만일 때만 「근사 추정」으로 붙는다
    verdict = page.inner_text('.mi-verdict')
    assert '계산 전' in verdict and '오토 어려움' not in verdict and '전투력 필요' not in verdict, verdict
    mixed = page.evaluate('''() => {const missing=R.find(s=>!MI.info.units.some(u=>u.id===s.uid)&&QK.d.sv[s.key]);
      const keys=[...Object.keys(miProfile().results).slice(0,3),missing.key];
      document.querySelectorAll('#own input').forEach(x=>x.checked=keys.includes(x.dataset.k));run();
      return {assumed:LASTQ[1].rows[0].b.assumed,final:simParty(LASTQ[1].rows[0]).units.filter(u=>u.stats_final).length}}''')
    assert mixed == {'assumed': 1, 'final': 3} and '일부 가정' in page.locator('.party[data-party="1"] .score-details').text_content(), mixed
    choose(page, '일일 재화 던전', '')
    assert page.evaluate('() => miProfile().rule') == 'normal'
    assert '미매핑 · 평균 가정' not in page.locator('.party[data-party="1"] .score-details').text_content()
    page.click('#tab-info')
    # 10/23 c2a3f20: 일일·장비 탐색·작전 하드·큐브도 내 정보 규칙(normal) — 「일반 능력치(미매핑 대체)」 표지가 없어야 함
    assert '일반 능력치' not in page.locator('#mi-meta').text_content()
    assert all('—' not in t for t in page.locator('#mi-list .mi-pw').all_text_contents())
    assert page.evaluate('() => document.documentElement.scrollWidth <= innerWidth')
    assert not ctx.errors, ctx.errors
    page.close()
    return True, 'fixed200·혼합·미매핑·계산 전 판정·390px'


def test_myinfo_sim(browser, ctx):
    """자동 확인을 끈 상태에선 시뮬이 안 돎, 버튼으로 내 정보 오토 확률과 최종 스탯 요청 검증(예선 포함)."""
    ctx.errors.clear()
    page = open_page(browser, ctx, info=SYNTH)
    choose(page, '작전 (일반)', 'SECTOR 1-3')
    assert page.evaluate('() => SIMQ.w === null && SIMQ.busy === null')
    assert page.get_attribute('.mi-verdict', 'data-state') == 'pending' and page.locator('.mi-verdict [data-verdict]').count() == 0
    page.evaluate('() => {SIMQ.n=10;run()}')
    page.click('.party[data-party="1"] button[data-sim="1"]')
    wait_sim_done(page)
    assert '클리어' in page.inner_text('.mi-verdict') and '수동 ' not in page.inner_text('.mi-verdict')
    assert page.evaluate('() => SIMQ.lastReq.req.teams.every(t=>t.party.units.every(u=>u.build==="none"&&u.stats_final))')
    assert page.locator('.manual-details').count() == 0
    assert page.evaluate(r'''() => {const t=LASTQ[1].rows.find(t=>ckey(t.combo)===document.querySelector('.party').dataset.team),r=SIMQ.res[simSig(cur[$('stage').value],t)];return !('man' in r)&&document.querySelector('.mi-verdict .verdict-number').textContent.replace(/\s/g,'')==='클리어'+Math.round(r.clear*100)+'%'}''')
    assert not ctx.errors, ctx.errors
    page.close()
    return True, '버튼 실행·최종 스탯 요청·오토 확률'


def test_share_link(browser, ctx):
    """링크 복사(⋯ 메뉴): 조건(c·s·rk·b)만. 「내 정보 보내기»(헤더): 조건 없이 #shared= 만 — 받는 쪽은 자동 시작 없이 그 정보로 보고
    (저장 안 함, #shared-bar) 휴대폰에서 스테이지를 직접 골라 돌림. 자기 내 정보는 그대로, 옛 g/p·잘못된 값 무시."""
    from urllib.parse import urlsplit, parse_qs
    page = open_page(browser, ctx, viewport={'width': 390, 'height': 844}, info=SYNTH)
    choose(page, '작전 (일반)', '37-3')
    page.evaluate('''() => { $('rk').value='3'; $('rk').dispatchEvent(new Event('change'));run();
      Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async text=>window.copied=text}});
    }''')
    settle(page)
    page.click('.party[data-party="1"] .score-details > summary')
    page.select_option('.party[data-party="1"] .bsel', '')
    # 1) 링크 복사: 조건만(내 정보 없음, 포함 체크 자체가 없음)
    if not page.locator('#optbox').evaluate('e => e.open'):
        page.click('#optbox > summary')
    assert page.locator('#share-mi').count() == 0
    page.click('#share-link')
    page.wait_for_function('() => !!window.copied')
    url = page.evaluate('() => window.copied')
    params = parse_qs(urlsplit(url).query, keep_blank_values=True)
    assert set(params) == {'c', 's', 'rk', 'b', 'ag', 'ao'}, params
    assert params['ag'] == ['0'] and params['ao'] == ['0'] and 'ae' not in params
    assert not urlsplit(url).fragment
    # 2) 내 정보 보내기: 헤더 «새로 불러오기(내 정보)» 옆, 조건 없이 #shared= 만
    page.evaluate('() => { window.copied = null }')
    send = page.locator('header.site-head #mi-send')
    assert send.is_visible() and send.get_attribute('aria-label') == '내 정보 보내기' and send.inner_text() == '보내기'   # 390px 은 짧게
    send.click()
    page.wait_for_function('() => !!window.copied')
    mi_url = page.evaluate('() => window.copied')
    page.wait_for_function('() => document.querySelector("#mi-send").textContent==="내 정보 보내기"', timeout=5000)   # «복사됨» 뒤 글자 복원
    assert not urlsplit(mi_url).query, mi_url
    assert urlsplit(mi_url).fragment.startswith('shared=')
    assert page.evaluate('() => document.documentElement.scrollWidth<=innerWidth')
    page.close()
    prefs = {'pn.rk': '"5"', 'pn.mode': '"auto"', 'pn.excl': '[]', 'pn.simauto': '0'}
    # 받는 쪽 A: 내 정보 없음 → 공유받은 정보로 보기, 저장 안 함
    recipient = browser.new_context(viewport={'width': 390, 'height': 844})
    target = recipient.new_page()
    attach(target, ctx)
    target.add_init_script(SEED_JS % json.dumps(prefs))
    target.goto(mi_url)
    target.wait_for_function('() => window._ready && MI.info && MI.shared && MI.growth && !MI.pending', timeout=60000)
    settle(target)
    # 조건이 없으니 자동으로 돌지 않고 시작 화면(자동 추천/직접 편성 고르기), 재점화 등은 받는 사람 설정(rk 5) 그대로
    assert target.locator('#start-screen').is_visible() and target.locator('#out').is_hidden()
    assert target.evaluate('() => !RECO.sharedPending && !RECO.timer && !REQ && $("rk").value') == '5'
    assert target.is_hidden('#mi-send')
    assert target.evaluate('() => MI.info.units.length') == 8
    assert target.evaluate('() => localStorage.getItem("pn.myinfo")') is None
    assert target.is_visible('#shared-bar') and '공유받은' in target.inner_text('#shared-bar')
    assert '공유받은' in target.inner_text('#mi-chip')
    assert 'shared=' not in target.evaluate('() => location.hash')
    got = target.evaluate('keys=>Object.fromEntries(keys.map(k=>[k,localStorage.getItem(k)]))', list(prefs))
    assert got == prefs, got
    assert target.evaluate('() => document.documentElement.scrollWidth<=innerWidth')
    target.screenshot(path=os.path.join(ctx.shots, 'share_recipient_mobile.png'), full_page=False)
    # 휴대폰에서 스테이지를 직접 골라 공유받은 정보로 돌림
    target.locator('#start-screen [data-pn-mode=reco]').click()
    choose(target, '작전 (일반)', 'SECTOR 1-3')
    target.locator('#out [data-k="idle"] [data-go]').click()
    wait_sim_done(target)
    assert target.locator('#out .party[data-party="1"]').count() == 1
    assert target.evaluate('() => MI.shared && MI.info.units.length===8 && localStorage.getItem("pn.myinfo")===null')
    # 저장하지 않았으므로 다시 열면 내 정보 없음 안내
    target.goto(ctx.base + '/index.html?auto=1')
    target.wait_for_function('() => window._ready')
    settle(target)
    assert target.locator('#out [data-k="miguide"]').count() == 1 and target.is_hidden('#shared-bar')
    # 잘못된 값·옛 육성(g/p) 링크는 기본값으로, g/p 는 쓰지 않음
    target.goto(ctx.base + '/index.html?c=bad&s=bad&g=0.8&p=123456&m=bad&rk=999&b=bad&pick=old&auto=1')
    target.wait_for_function('() => window._ready')
    assert target.evaluate('() => [contents[$("content").value].key,cur[$("stage").value].name,$("rk").value,$("mypow").value,!!SHARE.oldGrow]') == ['op', 'SECTOR 1-1', '0', '', True]
    target.goto(ctx.base + '/index.html?mode=manual&pick=old')
    target.wait_for_function('() => window._ready')
    assert target.evaluate("() => typeof MODE==='undefined' && !('m' in SHARE) && !document.querySelector('input[name=mode]')")   # 옛 수동 링크도 오토로 열림
    target.goto(ctx.base + '/index.html')
    target.wait_for_function('() => window._ready')
    assert target.input_value('#rk') == '5'
    recipient.close()
    # 받는 쪽 B: 자기 내 정보(57명)가 있음 → 공유 정보로 보다가 「내 정보로 돌아가기」, 저장된 자기 정보는 그대로
    recipient = browser.new_context(viewport={'width': 390, 'height': 844})
    target = recipient.new_page()
    attach(target, ctx)
    seed(target, FULL)
    target.goto(mi_url)
    target.wait_for_function('() => window._ready && MI.shared && MI.info.units.length===8 && MI.growth && !MI.pending', timeout=60000)
    mine = target.evaluate('() => JSON.parse(localStorage.getItem("pn.myinfo")).units.length')
    target.click('#shared-back')
    target.wait_for_function('() => !MI.shared && MI.info && MI.info.units.length===57 && !MI.pending', timeout=60000)
    assert mine == 57 and target.is_hidden('#shared-bar')
    recipient.close()
    return True, '조건만 링크/내 정보 보내기 링크·받는 쪽 자동 시작 없음·직접 스테이지 계산·받는 쪽 저장 안 함·공유 표시·자기 정보 복귀·잘못된 값·옛 g/p 무시·390px'


def test_sim_runs(browser, ctx):
    """Mock only Worker computation; real UI, request, result handling and cache signatures."""
    page = open_page(browser, ctx, viewport={'width': 390, 'height': 844})
    page.evaluate('''() => {SIMQ.auto=false;window.requests=[];
      window.simWorkers=[];
      window.Worker=class {constructor(){simWorkers.push(this)} postMessage(req){requests.push(req);this.req=req} terminate(){this.stopped=true}};
      // 팀마다 따로 온다(대기열): 일하는 작업자마다 결과 + done, 남은 팀이 없을 때까지
      window.completeSim=()=>{for(let g=0;g<50;g++){const w=simWorkers.find(w=>!w.stopped&&w._job!=null);if(!w)return;const r=w.req;
        w.onmessage({data:{type:'team',id:r.id,job:r.job,key:r.teams[0].key,result:{n:r.n_runs,clear:[0.35,0.65,0.9][r.job%3],ci:[0.2,0.8],ttk:10,gate:true}}});
        w.onmessage({data:{type:'done',id:r.id,job:r.job}})}};
    }''')
    assert page.locator('input[name="runs"]').count() == 0      # 시뮬은 100판으로 충분해서 판 수 선택(300판 정밀)을 없앴다
    page.click('button[data-sim="1"]')
    assert page.evaluate('() => requests.at(-1).n_runs') == 100
    page.evaluate('() => {SIMQ.auto=false;completeSim()}')
    assert page.locator('button[data-refine]').count() == 0
    assert page.evaluate('() => document.documentElement.scrollWidth<=innerWidth')
    page.screenshot(path=os.path.join(ctx.shots, 'share_runs_mobile.png'), full_page=True)
    page.close()
    return True, '100판 요청·300판 옵션 없음·390px'


def test_press_to_compute(browser, ctx):
    """「추천 편성 보기」: 누르기 전엔 계산 안 함 → 누르면 진행 화면만(예선 → 본선, 결과 카드 안 보임) → 끝나면 결과(판정은 모두 시뮬 기준), 조건을 바꾸면 안내로."""
    ctx.errors.clear()
    page = open_page(browser, ctx, query="?auto=0", simauto=None, wait=False)
    wait_myinfo(page)
    settle(page)
    assert page.locator('[data-k="idle"]').count() == 1 and page.locator('.qrow[data-key]').count() == 0
    assert page.evaluate('() => !!document.querySelector("#optbox #share-link") && !!document.querySelector("#mi-menu #mi-panel-clear") && !document.querySelector("#dbtn") && !!(document.querySelector(".mi-tabs").compareDocumentPosition(document.querySelector(".input-panel")) & Node.DOCUMENT_POSITION_FOLLOWING)')
    assert page.evaluate('() => SIMQ.w === null && SIMQ.busy === null')
    # 진행 중에 결과(.qbox)가 한 번이라도 보이면 기록한다
    page.evaluate('''() => {window.__seen={bad:0,pre:0,main:0,progress:0,mislabel:0};
      new MutationObserver(()=>{const o=document.getElementById('out'),pg=o.querySelector('[data-k="progress"]');
        if(pg){__seen.progress++;const tx=pg.textContent;if(SIMQ.screening&&/후보 거르는 중/.test(tx))__seen.pre++;
          if(SIMQ.screening&&/상위 팀 확인 중/.test(tx))__seen.mislabel++;if(!SIMQ.screening&&/상위 팀 확인 중/.test(tx))__seen.main++}
        if(o.querySelector('.party[data-party] .qbox')&&simWaiting(cur[$('stage').value]))__seen.bad++}).observe(document.getElementById('out'),{childList:true,subtree:true,characterData:true})}''')
    t0 = time.time()
    page.click('button[data-go]')
    page.wait_for_selector('#out [data-k="progress"]', timeout=10000)
    first = page.evaluate('() => ({qbox:document.querySelectorAll("#out .qbox").length, drawer:document.querySelector("#drawer").classList.contains("open")})')
    page.wait_for_selector('.party[data-party="1"] .qbox .qrow[data-key]', timeout=600000)
    wait_sim_done(page)
    dt = time.time() - t0
    seen = page.evaluate('() => window.__seen')
    res = page.evaluate('''() => {const st=cur[$('stage').value],k=scrKey(st,1),sc=SIMQ.scr[k];
      return {done:!!sc&&sc.done,n:sc&&sc.n,order:sc&&sc.order.length,pending:document.querySelectorAll('#out .qv.pending').length,
        sim:LASTQ[1].rows.every(t=>SIMQ.res[simSig(st,t)]),prog:Object.values(SIMQ.res).some(r=>r&&r.prog!=null),
        approx:document.querySelectorAll('#out .qv.approx').length}}''')
    page.screenshot(path=os.path.join(ctx.shots, 'desktop_press_result.png'), full_page=False)
    page.select_option('#stage', index=1)
    page.wait_for_selector('[data-k="idle"]')               # 조건을 바꾸면 결과를 비우고 안내로 돌아간다
    idle_rows = page.locator('.qrow[data-key]').count()
    assert page.locator('#gmode').count() == 1  # 결과→대기 전환에도 자세히의 그래프 설정 보존
    errs = list(ctx.errors)
    page.close()
    ok = (first == {'qbox': 0, 'drawer': False} and seen['bad'] == 0 and seen['pre'] > 0 and seen['main'] > 0
          and res['done'] and 3 < res['n'] <= 120 and res['order'] > 0 and res['pending'] == 0 and res['sim'] and res['prog']
          and res['approx'] == 0 and idle_rows == 0 and not errs)
    return ok, '%.0f초, 처음 %s, 진행 기록 %s, 결과 %s, 조건 변경 뒤 결과 %d, 오류 %s' % (dt, first, seen, res, idle_rows, errs[:2])


def test_skill_view(browser, ctx):
    """Lazy data, owned levels(내 정보), 상세 팝업의 스킬 레벨 → 스킬 설명 팝업, nested folds, glossary, keyboard and 390px layout."""
    for width in (1280, 390):
        ctx.errors.clear()
        page = open_page(browser, ctx, viewport={'width': width, 'height': 900 if width == 1280 else 844}, info=SYNTH)
        requests = []
        page.on('request', lambda r: requests.append(r.url) if '/savior_skills.json' in r.url else None)
        assert page.evaluate('() => !performance.getEntriesByType("resource").some(r=>r.name.includes("savior_skills.json"))')
        face = page.locator('.party[data-party="1"] .qrow .skill-face').first
        fkey = face.get_attribute('data-skill-open')
        face.click()
        page.wait_for_selector('#skills-body .skill-card')
        assert page.locator('#skills-body .skill-card').count() == 4
        own = page.evaluate('key => MI.info.units.find(u=>u.id===BYKEY[key].uid).skills', fkey)
        assert page.locator('#skills-body .skill-card').evaluate_all('(cards)=>cards.map(c=>+c.dataset.level)') == [own[k] for k in ('basic', 'special', 'ultimate', 'passive')]
        page.keyboard.press('Escape')
        assert not page.locator('#skills-dialog').is_visible()
        page.wait_for_function("b => b === document.activeElement && b.getAttribute(\"aria-expanded\")===\"false\"", arg=face.element_handle(), timeout=3000)
        choose(page, '작전 (일반)', 'SECTOR 1-3')
        page.click('#tab-info')
        page.click('#mi-list button[data-mi-sheet="1001"]')
        page.wait_for_selector('#mi-dlg-body .ms-head')
        assert page.locator('#mi-dlg-body .ms-skill b').all_text_contents() == ['Lv3', 'Lv4', 'Lv5', 'Lv2']
        page.click('#mi-dlg-body [data-skill-open]')
        page.wait_for_selector('#skills-body .skill-card')
        body = page.locator('#skills-body')
        assert body.locator('.skill-card').evaluate_all('(cards)=>cards.map(c=>+c.dataset.level)') == [3, 4, 5, 2]
        assert '쿨 5턴' in body.locator('[data-slot="special"] .skill-meta').inner_text()
        assert '다음 강화: Lv5' in body.locator('[data-slot="special"] .skill-next').inner_text()
        upgrades = body.locator('.skill-upgrades').first
        assert upgrades.get_attribute('open') is None
        upgrades.locator('summary').click()
        assert upgrades.locator('.achieved').count() == 3 and upgrades.locator('.unlearned').count() == 7
        term = body.locator('.skill-description .skill-term').first
        term.click()
        assert term.get_attribute('aria-expanded') == 'true'
        assert term.locator('..').locator('.skill-tip').is_visible()
        assert term.get_attribute('title') == term.locator('..').locator('.skill-tip').inner_text()
        assert page.evaluate('''() => {const d=document.querySelector('#skills-dialog');return document.documentElement.scrollWidth<=innerWidth && d.scrollWidth<=d.clientWidth && d.getBoundingClientRect().right<=innerWidth}''')
        page.screenshot(path=os.path.join(ctx.shots, 'skills_myinfo_%d.png' % width), full_page=False)
        page.click('#skills-dialog [data-skill-close]')
        assert not page.locator('#skills-dialog').is_visible() and page.locator('#mi-dlg').is_visible()
        page.click('#mi-dlg [data-mi-dlg-close]')
        assert not page.locator('#mi-dlg').is_visible()
        page.click('#tab-reco')
        settle(page)
        card = page.locator('.party[data-party="1"] .skill-open-card').first
        key = card.get_attribute('data-skill-open')
        expected = page.evaluate('key => MI.info.units.find(u=>u.id===BYKEY[key].uid).skills', key)
        card.focus()
        page.keyboard.press('Enter')
        page.wait_for_selector('#skills-body .skill-card')
        assert page.locator('#skills-body .skill-card').evaluate_all('(cards)=>cards.map(c=>+c.dataset.level)') == [expected[k] for k in ('basic', 'special', 'ultimate', 'passive')]
        assert page.evaluate('''() => {const d=document.querySelector('#skills-dialog');return document.documentElement.scrollWidth<=innerWidth && d.scrollWidth<=d.clientWidth && d.getBoundingClientRect().right<=innerWidth}''')
        assert page.locator('#skills-dialog').evaluate('(d)=>d.contains(document.activeElement)')
        modal_term = page.locator('#skills-body .skill-description .skill-term').first
        modal_term.click()
        page.evaluate('() => SKILLS.refresh()')
        assert modal_term.get_attribute('aria-expanded') == 'true'
        page.screenshot(path=os.path.join(ctx.shots, 'skills_reco_%d.png' % width), full_page=False)
        page.click('[data-skill-close]')
        assert card.evaluate('(b)=>b===document.activeElement')
        assert len(requests) == 1, requests
        assert not ctx.errors, ctx.errors
        page.close()
    return True, 'desktop/390px: 4 slots, owned levels, 상세 팝업 → 스킬 팝업, folds, glossary, keyboard, lazy fetch once, no overflow'


def test_skill_retry(browser, ctx):
    """A failed lazy request can be retried without reloading the page."""
    page = open_page(browser, ctx)
    page.route('**/data/savior_skills.json*', lambda route: route.fulfill(status=503, body='unavailable'))
    page.locator('.skill-open-card').first.click()
    page.wait_for_selector('[data-skill-retry]')
    page.unroute('**/data/savior_skills.json*')
    page.click('[data-skill-retry]')
    page.wait_for_selector('#skills-body .skill-card')
    assert page.locator('#skills-body .skill-card').count() == 4
    page.close()
    return True, 'failed fetch → retry → skill cards'


def test_myinfo_full(browser, ctx):
    """내 정보 카드 → 상세 팝업(#mi-dlg): 지연 로드·계산 1회, 능력치 8칸·스킬 4칸·장비 6부위, 시뮬 사용 표시(작전 on / 미매핑 off), 닫기·Esc, 390px 가로 넘침 없음."""
    for width in (1280, 390):
        ctx.errors.clear()
        page = open_page(browser, ctx, viewport={'width': width, 'height': 900}, info=SYNTH)
        choose(page, '작전 (일반)', 'SECTOR 1-3')
        page.evaluate('''() => {window.detailCalls=0;const f=MyInfoStats.final_stats;
          MyInfoStats.final_stats=(...a)=>{if(a[4])detailCalls++;return f(...a)}}''')
        page.click('#tab-info')
        assert page.evaluate('() => detailCalls') == 0
        assert page.evaluate('() => !performance.getEntriesByType("resource").some(r=>r.name.includes("myinfo_view.json"))')
        assert page.locator('#mi-list .mi-pick').count() == 8
        button = page.locator('#mi-list button[data-mi-sheet="1001"]')
        assert button.get_attribute('aria-haspopup') == 'dialog'
        button.focus()
        page.keyboard.press('Enter')
        page.wait_for_selector('#mi-dlg-body .ms-head')
        dlg = page.locator('#mi-dlg')
        assert dlg.evaluate('d => d.open')
        assert page.evaluate('() => detailCalls') == 1
        assert page.evaluate('() => performance.getEntriesByType("resource").some(r=>r.name.includes("myinfo_view.json"))')
        body = page.locator('#mi-dlg-body')
        assert body.locator('.ms-grid .ms-tiles').first.locator('.ms-tile').count() == 8
        assert body.locator('.ms-skill').count() == 4
        assert body.locator('.mi-gear').count() == 6  # synthetic item 800001 maps to slot 0 in the public slot table
        assert body.locator('.ms-sim.on').count() == 1, body.locator('.ms-sim').inner_text()
        power = body.locator('.ms-power b').inner_text()
        assert power == page.evaluate('() => miProfile().results[R.find(s=>s.uid===1001).key].power.toLocaleString("ko-KR",{maximumFractionDigits:8})'), power
        fit = page.evaluate('''() => {const d=document.querySelector('#mi-dlg');
          return {sw:document.documentElement.scrollWidth, iw:innerWidth, dsw:d.scrollWidth, dcw:d.clientWidth, right:Math.round(d.getBoundingClientRect().right)}}''')
        assert fit['sw'] <= fit['iw'] and fit['dsw'] <= fit['dcw'] and fit['right'] <= fit['iw'], fit
        page.screenshot(path=os.path.join(ctx.shots, 'myinfo_sheet_%d.png' % width), full_page=False)
        page.click('#mi-dlg [data-mi-dlg-close]')
        assert not dlg.evaluate('d => d.open')
        # 일일 재화 던전도 내 정보 규칙(10/23 c2a3f20) — 상세가 「이 수치로 시뮬」, Esc 로 닫힘
        page.click('#tab-reco')
        choose(page, '일일 재화 던전', '')
        page.click('#tab-info')
        page.click('#mi-list button[data-mi-sheet="1001"]')
        page.wait_for_selector('#mi-dlg-body .ms-head')
        assert page.locator('#mi-dlg-body .ms-sim.on').count() == 1 and '이 수치로 모의 전투' in page.inner_text('#mi-dlg-body .ms-sim')
        page.keyboard.press('Escape')
        assert not dlg.evaluate('d => d.open')
        assert page.evaluate('() => document.documentElement.scrollWidth<=innerWidth')
        assert not ctx.errors, ctx.errors
        page.close()
    return True, '1280/390px: 지연 로드·계산 1회, 능력치·스킬·장비, 시뮬 사용 표시, 닫기·Esc, 가로 넘침 없음'


def test_graph_evidence(browser, ctx):
    """근거 보기 켬 → 그래프 그려짐 → 선 탭 시 syn_detail.json 요청 후 근거 표시."""
    ctx.errors.clear()
    page = open_page(browser, ctx)
    # 근거 보기(show-why) 켜기
    page.click('.party[data-party="1"] .score-details > summary')
    page.check('#showwhy')
    settle(page)
    # cytoscape가 로드·그려질 때까지 대기(cy 전역이 null이 아님)
    page.wait_for_function("() => typeof cy !== 'undefined' && cy && typeof cy.edges === 'function'", timeout=30000)   # let 전역(window 속성 아님 — cy 는 id=cy 요소)
    cy_drawn = page.evaluate("() => cy != null && cy.edges().length > 0")
    # 첫 번째 엣지 탭 — 로딩 중 표시 후 근거로 교체
    page.evaluate("() => cy.edges()[0].trigger('tap')")
    page.wait_for_function("() => !$('cyinfo').innerHTML.includes('불러오는 중')", timeout=15000)
    info_text = page.inner_text("#cyinfo")
    # syn_detail.json이 요청됐는지 확인
    syn_loaded = page.evaluate("() => _sd != null")
    # 두 번째 탭: 이미 _sd 있으므로 다시 요청 안 함(캐시)
    req_count = page.evaluate("""() => {
      let n = 0;
      const orig = window.fetch;
      window.fetch = (...a) => { if (String(a[0]).includes('syn_detail')) n++; return orig(...a); };
      cy.edges().length > 1 && cy.edges()[1].trigger('tap');
      window.fetch = orig;
      return n;
    }""")
    errs = list(ctx.errors)
    page.screenshot(path=os.path.join(ctx.shots, "graph_evidence.png"))
    page.close()
    ok = (cy_drawn and syn_loaded and info_text and "불러오는 중" not in info_text
          and "불러오지 못했음" not in info_text and req_count == 0 and not errs)
    return ok, "그래프 그려짐 %s, syn_detail 로드 %s, 근거 표시 %s, 2차 탭 재요청 %d, 오류 %s" % (
        cy_drawn, syn_loaded, bool(info_text), req_count, errs[:1])


def test_guild_defense(browser, ctx):
    """길드방어전(시즌제): 콘텐츠 이름에 시즌 기간, 기본 스테이지=EX, 안내 패널(최고 점수 조합·가설 A/B·추정 배지·재사용 제한·기준일),
    단계 선택 반영, 시즌 종료 뒤 「갱신 대기」, 다른 콘텐츠로 바꾸면 패널 숨김, 추천 4명이 나오고 콘솔 오류 0"""
    ctx.errors.clear()
    G = current_guild()
    season, levels = G["season"], G["challenge"]["levels"]
    title = "길드방어전(%s %s~%s)" % (season["label"], *(season[k][5:10].replace("-", "/") for k in ("start", "end")))
    page = open_page(browser, ctx)
    names = page.eval_on_selector("#content", "s => [...s.options].map(o => o.textContent)")
    name = next(n for n in names if n.startswith("길드방어전"))
    page.select_option("#content", label=name)
    settle(page)
    # daily에서 삭제한 옛 추천 칸을 되살리지 않는다. 같은 추천·계산은 legacy로 검사.
    assert page.locator('#out').is_hidden() and page.locator('#out > *').count() == 0
    assert page.locator('#stage').is_hidden() and page.locator('#guild-panel').is_hidden()
    page.evaluate("D.guild.search.preset='legacy';refreshTabs()")
    settle(page)
    page.wait_for_selector('#out .party[data-party="1"] .rowcards .gc', timeout=30000)
    first_stage = page.eval_on_selector("#stage", "s => s.selectedOptions[0].textContent")
    panel = page.locator("#guild-extra")
    shown = panel.is_visible()
    text = page.locator('#guild-panel').text_content() + panel.text_content()
    reference_rows = page.locator('#guild-panel [data-k="gd-summary-table"] tbody tr').count()
    sim_data_ok = page.evaluate("""() => D.guild.sim.growth.join(',') === '1,1.5,2,2.5,3'
        && D.guild.sim.sets.max.join(',') === '3,3,3,3'
        && D.guild.sim.teams.every(t => !!t.bySets.max.fracBySupport)
        && D.guild.sim.growth.every(g => ['off','max'].includes(GuildView.simExpect(D.guild,D.guild.sim,g).set))""")
    cards = page.locator('.party[data-party="1"] .rowcards .gc').count()
    gim = page.locator('.party[data-party="1"] .gimrow[data-code="TARGET_PRIORITY"]').count()
    open_fold(page, "gd-effects")
    page.select_option('#guild-extra select[data-g="level"]', "6")
    page.wait_for_function("() => document.querySelector('#guild-extra [data-k=gd-levels] tr.cur').firstElementChild.textContent==='6'")
    sel6 = panel.locator('[data-k="gd-levels"] tr.cur').inner_text()
    page.click('#guild-extra button[data-g="best"]')
    best_back = panel.locator('select[data-g="level"]').input_value() == str(len(levels))
    # 시즌 종료 뒤 표시: 화면 함수에 시즌 종료 시각과 그 1초 전을 넣어 본다(실제 오늘 날짜와 무관하게 판정)
    stale = page.evaluate("end => GuildView.panelHtml(D.guild, null, 7, Date.parse(end), esc)", season["end"])
    live = page.evaluate("end => GuildView.panelHtml(D.guild, null, 7, Date.parse(end) - 1000, esc)", season["end"])
    page.select_option("#stage", index=1)
    page.dispatch_event("#stage", "change")
    settle(page)
    lower = panel.text_content()
    choose(page, "작전 (일반)", "36")
    hidden = not panel.is_visible()
    errs = list(ctx.errors)
    page.close()
    # 현재 날짜에 따른 미오픈 접미사는 test_season_gate에서 별도로 검사함.
    ok = (name.removesuffix(" [미오픈]") == title and first_stage.startswith("7단계 EX") and shown and cards == 4
          and season["boss"]["name"] in text and "최대 기대 점수" not in text and "최고 클리어 단계" not in text
          and sim_data_ok and reference_rows == 0
          and "기준" in text and "+%g%%" % levels[5]["score"] in sel6 and best_back
          and "갱신 대기" in stale and "갱신 대기" not in live and "6단계" in lower
          and hidden and not errs)
    return ok, "%s / %s / 카드 %d / 기믹줄 %d / 패널 %s / 오류 %s" % (name, first_stage, cards, gim, shown, errs[:2])


def test_guild_season_rollover(browser, ctx):
    """현재 시즌 종료 시각을 넘기면 daily의 시즌 안내도 갱신됨(종료 10초 전에서 20초 진행)."""
    ctx.errors.clear()
    before_end = _dt.datetime.fromisoformat(current_guild()["season"]["end"]) - _dt.timedelta(seconds=10)
    page = open_page(browser, ctx, season_bypass=False, setup=lambda pg: pg.clock.install(time=before_end))
    names = page.eval_on_selector("#content", "s => [...s.options].map(o => o.textContent)")
    page.select_option("#content", label=next(n for n in names if n.startswith("길드방어전")))
    settle(page)
    page.wait_for_selector('#guild-search [data-gs="start"]', timeout=30000)
    assert page.locator('#guild-panel').is_hidden()
    before = page.locator('#season-note').is_visible()
    assert page.locator('#season-chip').is_hidden()
    assert page.locator('#guild-search [data-gs="start"]').is_enabled()
    page.clock.fast_forward(20000)
    page.wait_for_function("document.querySelector('#season-note').textContent.includes('시즌 종료')", timeout=10000)
    after = page.locator('#season-note').is_visible()
    assert page.locator('#season-chip').inner_text() == '미오픈'
    assert '새 시즌 자료 반영 전' in page.locator('#season-note').inner_text()
    assert page.locator('#guild-search [data-gs="start"]').is_disabled()
    errs = list(ctx.errors)
    page.close()
    return before == 0 and after == 1 and not errs, "전 %d / 후 %d / 오류 %s" % (before, after, errs[:2])


def test_guild_search(browser, ctx):
    """길방 «내 정보로 최고 점수 편성 찾기»: 내 정보가 없으면 버튼 없음 안내, 있으면 예선→본선을 브라우저 작업자로 끝까지 돌려
    기대 점수 순위 표가 나오고, 옛 선택 효과는 요청에서 0이며 화면에 없음. 길방이 아닌 스테이지에서는 숨김. (시험 속도를 위해 탐색 크기만 줄여 돌린다)"""
    ctx.errors.clear()
    page = open_page(browser, ctx)
    # 이 시험은 legacy 예선/본선 경로를 검사함. 콘텐츠를 열기 전에 프리셋을 정해
    # 참고 접힘·단계 선택도 해당 경로로 그린다(daily에서는 직접 편성에만 있음).
    page.evaluate("D.guild.search.preset='legacy'")
    names = page.eval_on_selector("#content", "s => [...s.options].map(o => o.textContent)")
    page.select_option("#content", label=next(n for n in names if n.startswith("길드방어전")))
    settle(page)
    shown = page.locator("#guild-search").is_visible()
    has_btn = page.locator('#guild-search button[data-gs="start"]').count()
    # 탐색 크기를 줄인다(풀 8명·상위 2팀·단계 4 하나·판수 2) — 로직은 그대로
    # 지원은 시즌마다 바뀌므로 현재 시즌 후보에서 고른다(직업 제한이 없는 것 = 어느 팀이든 본선에서 실제로 돌아감)
    search = current_guild()["search"]
    support = next(s for s in search["final"]["supports"] if s != "none" and s not in search["supportRole"])
    page.evaluate("""support => {const S=D.guild.search;S.poolSize=8;S.minRole={'서포터':1,'디펜더':1};S.minPowerRatio=0;S.screen2={keep:3,runs:2};S.finalists=2;S.screen.runs=2;S.final.runs=2;S.final.levels=[4];S.final.supports=['none',support]}""", support)
    page.evaluate("""() => {
      GS.sel={level:3,tiers:[3,2,1,3],support:'none'};window.__guildSets=[];window.__guildSupports=[];
      const post=Worker.prototype.postMessage;
      Worker.prototype.postMessage=function(m,...rest){for(const t of m.teams||[])if(t.options?.guild){__guildSets.push(t.options.guild.sets);__guildSupports.push(t.options.guild.support)}return post.call(this,m,...rest)};
    }""")
    page.click('#guild-search button[data-gs="start"]')
    # 계산 오류로 끝나면 제한 시간까지 기다리지 않고 화면의 오류 문구로 바로 실패한다
    page.wait_for_selector('#guild-search [data-k="gs-best"], #guild-search [data-k="gd-search-err"]', timeout=540000)
    failed = page.locator('#guild-search [data-k="gd-search-err"]')
    assert failed.count() == 0, failed.inner_text()
    assert page.locator('#guild-search [data-k="gs-best"]').is_visible()
    assert page.evaluate('[...new Set(__guildSupports)].sort()') == sorted(['none', support])
    open_fold(page, 'gs-results')
    rows = page.locator('#guild-search [data-k="gd-search-table"] tbody tr').count()
    txt = page.locator('#guild-search').text_content()
    score_ok = page.evaluate("""() => [...document.querySelectorAll('#guild-search tbody tr')].every(tr => /^[0-9,]+$/.test(tr.children[4].innerText.trim()) && +tr.children[4].innerText.replace(/,/g,'') > 0)""")
    assert page.evaluate('__guildSets.length>0 && __guildSets.every(s=>s.length===4 && s.every(v=>v===0))')
    assert '선택 효과' not in txt and '(가정)' not in txt
    # 숨긴 효과의 옛 저장값만 바뀌어도 같은 계산 조건임.
    open_fold(page, "gd-effects")
    assert page.locator('#guild-extra select[data-g="set"]').count()==0
    page.evaluate('GS.sel.tiers=[1,1,1,1];renderGuild()')
    assert page.locator('#guild-search [data-k=gd-search-stale]').count()==0
    page.select_option("#stage", index=1)
    page.dispatch_event("#stage", "change")
    settle(page)
    hidden = not page.locator("#guild-search").is_visible()
    errs = list(ctx.errors)
    page.close()
    ok = shown and has_btn == 1 and 1 <= rows <= 5 and score_ok and "상위 점수" in txt and hidden and not errs
    return ok, "패널 %s / 버튼 %d / 결과 %d줄 / 점수 %s / 숨김 %s / 오류 %s" % (shown, has_btn, rows, score_ok, hidden, errs[:2])


def test_guild_search_dropped(browser, ctx):
    """BFB 보관 시즌: Worker 메시지→3단계 탐색→협공 제외·점수·해제 후 복귀."""
    page = open_page(browser, ctx, setup=season_setup(sys.modules[__name__], 30111))
    names = page.locator('#content option').all_text_contents()
    page.select_option('#content', label=next(n for n in names if n.startswith('길드방어전')))
    settle(page)
    page.evaluate("""() => {
      MI.brkLv={};  // 브레이크 미보유의 기존 3단계 경로. 4단계는 test_guild_break_search.
      const S=D.guild.search;
      Object.assign(S,{preset:'legacy',poolSize:5,minPowerRatio:0,minRole:{},minFront:0,minDealer:0,banCoop:true,
        screen2:{keep:5,runs:2},finalists:5});
      S.screen.runs=2;S.final.runs=2;S.final.levels=[4];S.final.supports=['none',S.final.supports[0]];
      window.__jobs=[];window.__banned=null;
      window.Worker=class {
        postMessage(req){
          __jobs.push(req);
          for(const t of req.teams){
            const key=t.party.units.map(u=>u.key).sort().join(',');
            if(!__banned)__banned=key;
            const banned=key===__banned;
            const result={n:req.n_runs,clear:banned?1:0.5,prog:banned?1:0.5,
              progs:banned?[1,1]:[0,1],via:banned?{forced_coop:0.1}:{trigger:1}};
            setTimeout(()=>{if(!this.dead)this.onmessage({data:{id:req.id,type:'team',key:t.key,result}})},0);
          }
          setTimeout(()=>{if(!this.dead)this.onmessage({data:{id:req.id,type:'done'}})},0);
        }
        terminate(){this.dead=true}
      };
    }""")
    page.click('#guild-search [data-gs="start"]')
    page.wait_for_selector('#guild-search [data-k="gs-best"]')
    open_fold(page, 'gs-results')
    open_fold(page, 'gs-options')
    notes = page.locator('#guild-search [data-k="gd-notes"]')
    notes.locator('summary').click()
    dropped = notes.locator('[data-k="gd-search-dropped"]')
    assert dropped.is_visible() and dropped.inner_text().endswith('팀: 1개')
    state = page.evaluate("""() => ({dropped:GSR.dropped,rows:GSR.rows.length,
      banned:GSR.rows.some(r=>r.keys.slice().sort().join(',')===__banned),
      phases:[...new Set(__jobs.map(j=>j.seed))].sort(),
      scores:GSR.rows.map(r=>r.score),
      expected:GuildView.scoreAt(D.guild,GuildView.extraPct(D.guild,4,gsTiers()),1)})   // 순위 점수 = 판별 점수 상위 20% 평균(2판이면 최고 1판 = 상한)""")
    assert state['dropped'] == 1 and state['rows'] == 4 and not state['banned'], state
    assert state['phases'] == [1, 2, 3] and all(s == state['expected'] and s > 0 for s in state['scores']), state
    shown = page.locator('#guild-search tbody tr').all_text_contents()
    assert len(shown) == 4 and all(format(state['expected'], ',') in row for row in shown), shown
    page.uncheck('#guild-search [data-gs="coop"]')
    page.click('#guild-search [data-gs="start"]')
    page.wait_for_selector('#guild-search [data-k="gs-best"]')
    open_fold(page, 'gs-results')
    assert page.evaluate("() => GSR.dropped===0 && GSR.rows.length===5 && GSR.rows.some(r=>r.keys.slice().sort().join(',')===__banned)")
    assert page.locator('[data-k="gd-search-dropped"]').count() == 0
    assert not ctx.errors, ctx.errors
    page.close()
    return True, '협공 1팀 제외→4팀/판별 기대 점수 표시, 제외 해제→5팀 복귀'


def test_stage_search(browser, ctx):
    """스테이지 검색: 데스크톱·폰 모두 메뉴를 열지 않아도 보이고, 띄어 쓴 낱말은 모두 들어간 스테이지만(대소문자 무시)"""
    ctx.errors.clear()
    out = []
    for vp in ({"width": 1280, "height": 900}, {"width": 390, "height": 844}):
        page = open_page(browser, ctx, viewport=vp)
        assert page.locator('#tab').count() == 0
        assert '섹터 / 지역' not in page.locator('#filters').inner_text()
        vis = page.locator("#q").is_visible() and not page.locator('#optbox').evaluate('e => e.open')
        page.select_option('#content', value=page.evaluate("String(contents.findIndex(c=>c.key==='clo'))"))
        settle(page)
        page.fill("#q", "달 floor 36")
        settle(page)
        opts = page.eval_on_selector_all("#stage option", "o => o.map(x => x.textContent)")
        names = page.evaluate("cur.map(s => (s.tabLabel + ' ' + (s.label || s.name)).toLowerCase())")
        multi = bool(opts) and all('달' in n and 'floor' in n and '36' in n for n in names)
        multi = multi and names[0].endswith('floor 36')   # 숫자는 딱 맞는 것 먼저(136·236 보다 앞)
        page.fill("#q", "")
        settle(page)
        restored = page.evaluate("cur.length === contents.find(c => c.key === 'clo').stages.length")
        duplicates = page.locator('#stage option').all_text_contents()
        assert any('달 회랑 · FLOOR 100' in s for s in duplicates)
        assert any('태양 회랑 · FLOOR 100' in s for s in duplicates)
        # 같은 이름의 다른 회랑도 공유 고유값으로 열리고 새로고침 뒤 유지됨.
        for corridor in ['달 회랑', '태양 회랑']:
            page.fill('#q', corridor + ' 100')
            page.select_option('#stage', value=page.evaluate("String(cur.findIndex(s=>s.name==='FLOOR 100'))"))
            url = page.evaluate('shareUrl()')
            page.goto(url)
            wait_myinfo(page)
            assert page.evaluate("cur[$('stage').value].tab") == corridor
            assert page.evaluate("cur[$('stage').value].name") == 'FLOOR 100'
            assert page.evaluate("cur.length===contents[$('content').value].stages.length")
            page.reload(); wait_myinfo(page)
            assert page.evaluate("cur[$('stage').value].tab") == corridor
            assert page.locator('#tab').count() == 0
        page.close()
        out.append((vis, multi, restored, len(opts)))
    # 스테이지가 적은 콘텐츠(길드 방어전 등)는 검색창을 숨긴다
    page = open_page(browser, ctx)
    few = page.evaluate("contents.filter(c => !raidUi(c) && c.stages.length <= SEARCH_MIN).map(c => contents.indexOf(c))")
    hid = True
    for i in few[:3]:
        page.select_option('#content', value=str(i))
        settle(page)
        hid = hid and page.locator("#q").is_hidden()
    page.close()
    out.append(('짧은 목록 숨김', len(few), hid))
    errs = list(ctx.errors)
    ok = all(v and m and r for v, m, r, _ in out[:2]) and hid and not errs
    return ok, "데스크톱/폰 (보임·여러 낱말·지우면 전체·결과 수) %s / 오류 %d" % (out, len(errs))


def test_equip_goal_option(browser, ctx):
    """3별 목표 옵션: 장비 탐사·격전 의뢰에서만 보이고, «60턴 안에 클리어»면 안내 문구가 있고 «클리어만»이면 사라짐"""
    ctx.errors.clear()
    page = open_page(browser, ctx)
    page.evaluate("() => { document.getElementById('optbox').open = true }")
    hidden_op = page.locator("#goalbox").is_hidden()
    choose(page, "장비 탐사", "혹한")
    page.wait_for_selector('.party[data-party="1"] .qbox')
    vis = page.locator("#goalbox").is_visible()
    note_on = page.locator('.qbox [data-k="starnote"]').count() > 0
    page.select_option("#goal", "0")
    settle(page)
    page.wait_for_selector('.party[data-party="1"] .qbox')
    note_off = page.locator('.qbox [data-k="starnote"]').count() == 0
    saved = page.evaluate("() => localStorage.getItem('pn.goal')")
    # 격전 의뢰도 장비 탐사와 같은 3별 미션(65·60턴, 클라 표 SS_EVENT_CLASH 18곳) → 같은 옵션·안내·시뮬 star_turns
    page.select_option("#goal", "60")
    choose(page, '격전 의뢰', '폐쇄된 심상')
    page.wait_for_selector('.party[data-party="1"] .qbox')
    clash_vis = page.locator("#goalbox").is_visible()
    clash_note = page.locator('.qbox [data-k="starnote"]').count() > 0
    clash_opt = page.evaluate("() => simOpt('clash').star_turns === 60 && !simOpt('op').star_turns")
    errs = list(ctx.errors)
    page.close()
    ok = hidden_op and vis and note_on and note_off and saved == '"0"' and clash_vis and clash_note and clash_opt and not errs
    return ok, "작전에서 숨김 %s / 장비 탐사 표시 %s / 안내 켬 %s / 끔 %s / 저장 %s / 격전 의뢰 표시 %s·안내 %s·시뮬 %s / 오류 %d" % (hidden_op, vis, note_on, note_off, saved, clash_vis, clash_note, clash_opt, len(errs))


def test_cosmo_search(browser, ctx):
    """코스모 게이트 «3보스 최고 점수 편성 찾기»(가상 계정 전원 로스터): 코스모에서만 패널 표시, 난이도 선택 뒤 찾기 -> 완료,
    표에 보스 3행 + 합계, 12명 모두 다름, 합계 = 세 팀 점수 합, 취소 버튼, 콘솔 오류 0. (시험 속도를 위해 탐색 크기만 줄인다)"""
    ctx.errors.clear()
    page = open_page(browser, ctx, raid_ui=True)
    panel = page.locator("#cosmo-search")
    hidden_first = not panel.is_visible()
    page.select_option("#content", label=next(l for l in page.eval_on_selector_all("#content option", "o => o.map(x => x.textContent)") if l.startswith("코스모 게이트(시즌")))
    settle(page)
    season_ui = page.evaluate("() => [document.getElementById('filters').hidden, document.querySelector('.stage-filter').hidden, document.getElementById('out').innerText.trim()]")
    assert season_ui[0] and season_ui[1] and season_ui[2] == "", "시즌 화면에 섹터·스테이지 선택이나 보스별 추천이 남아 있음: %r" % (season_ui,)
    shown = panel.is_visible()
    has_btn = page.locator('#cosmo-search button[data-cs="start"]').count()
    assert page.locator('#cosmo-search input[data-cs="fast"]').count() == 0, '빠른 탐색(실험) 체크는 11/22 삭제'
    # 시험 풀은 maxPool=12(역할 보충 가능)로 줄이되 후보 조합은 모두 유지한다. keep=40은 시즌에 따라 중복 없는 삼중까지 잘라 냄.
    page.evaluate("""() => {const S=D.cosmoRaid.search;S.maxPool=12;const pool=CosmoSearch.poolAll(CosmoSearch.searchSettings(S,false),csProfile().results,R);for(const r of R)if(!pool.some(x=>x.key===r.key))EXCL.add(r.key);S.screen.runs=1;S.rerank.keep=Number.MAX_SAFE_INTEGER;S.rerank.runs=2;S.combine.topTriples=3;S.final.runs=2;try{localStorage.removeItem('pn.cosmo.speed.v2');localStorage.setItem('pn.cosmo.speed',JSON.stringify({sec:[999,999,999,999],workers:4}))}catch(e){}}""")
    # 난이도는 «탐색 설정» 접기 안(1c202b7부터 기본 닫힘). 18eee72 가 빠른 탐색 체크와 함께 이 열기까지 지웠음
    assert not page.locator('[data-fold="cs-options"]').evaluate('e=>e.open'), '탐색 설정은 기본 접힘'
    open_fold(page, 'cs-options')
    page.select_option('#cosmo-search select[data-cs="level"]', "3")
    lvl = page.eval_on_selector('#cosmo-search select[data-cs="level"]', "s => s.value")
    # 시작 전 안내: 이 PC 속도를 모르면 «시작하면 몇 초 뒤 예상 시간이 표시됨»
    pre0 = page.locator('#cosmo-search [data-k="cs-eta-pre"]').all_text_contents()
    pre0_ok = len(pre0) == 1 and "시작하면 몇 초 뒤 예상 시간이 표시됨" in pre0[0]
    # 취소: 진행 표시가 보이면 눌러 처음 상태로 돌아가고, 잠시 뒤에도 결과가 끼어들지 않아야 함
    page.click('#cosmo-search button[data-cs="start"]')
    page.wait_for_selector('#cosmo-search [data-k="cs-progress"]', timeout=30000)
    page.wait_for_function("document.querySelector('#cosmo-search [data-k=cs-eta]')?.textContent.includes('남은 시간')")
    eta_run = page.locator('#cosmo-search [data-k="cs-eta"]').all_text_contents()
    eta_run_ok = len(eta_run) == 1 and "남은 시간" in eta_run[0]
    # 진행 갱신 때 취소 버튼을 다시 만들지 않음(같은 요소가 유지되는지)
    page.evaluate("""() => { window.__cancelBtn = document.querySelector('#cosmo-search button[data-cs="cancel"]') }""")
    page.wait_for_timeout(600)
    keep_btn = page.evaluate("""() => CSR.phase !== 'run' || document.querySelector('#cosmo-search button[data-cs="cancel"]') === window.__cancelBtn""")
    page.click('#cosmo-search button[data-cs="cancel"]')
    page.wait_for_selector('#cosmo-search button[data-cs="start"]', timeout=5000)
    page.wait_for_timeout(1500)
    cancel_ok = page.evaluate("() => CSR.phase === 'idle' && !CSR.handle") and page.locator('#cosmo-search [data-k="cs-table"]').count() == 0
    # 실제 완주
    page.evaluate('() => { CSR.learned=false; CSR.audit=null; }')  # 완주가 학습 선별 기록을 새로 채우는지(fast·fastSkipped 는 18eee72 에서 필드째 삭제)
    page.click('#cosmo-search button[data-cs="start"]')
    page.wait_for_selector('#cosmo-search [data-k="cs-table"], #cosmo-search [data-k="cs-err"]', timeout=300000)
    err_txt = page.locator('#cosmo-search [data-k="cs-err"]').all_text_contents()
    assert not err_txt, err_txt
    assert page.evaluate('() => CSR.learned && Array.isArray(CSR.audit) && !("fast" in CSR) && !("fastSkipped" in CSR)'), '일반 탐색 완료 시 학습 선별 기록, 옛 실험 필드 없음'
    rows = page.locator('#cosmo-search [data-k="cs-best"] [data-k="cs-team"]').count()
    state = page.evaluate("""() => { const r = CSR.rows[0]; const keys = r.teams.flatMap(t => t.keys);
      return {n: CSR.rows.length, bosses: r.teams.map(t => t.boss), expected: D.cosmoRaid.bosses.map(b=>b.key), uniq: new Set(keys).size, nkeys: keys.length, sum: r.sum,
              parts: r.teams.reduce((a, t) => a + CosmoSearch.metric(t.st, CSR.mode), 0), level: CSR.level, phase: CSR.phase,
              shown: document.querySelector('[data-k=cs-sum]').textContent.replace(/,/g, '')} }""")
    names = page.locator('#cosmo-search [data-k="cs-best"] .cs-bh > b').all_text_contents()[:3]
    # 완주하면 이 PC 속도가 저장되고, 끝난 화면의 시작 전 안내가 «예상 약 …»(저장 속도 기준)으로 바뀜
    speed = page.evaluate("() => { try { return JSON.parse(localStorage.getItem('pn.cosmo.speed.v2')) } catch (e) { return null } }")
    want_w = page.evaluate("() => csWorkers()")        # 작업자 수 자동 결정(코어·메모리·모바일): 저장된 속도의 작업자 수와 같아야 하고 코어 수를 넘지 않음
    cores = page.evaluate("() => navigator.hardwareConcurrency || 4")
    speed_ok = bool(speed) and len(speed.get("sec", [])) == 4 and all(x > 0 for x in speed["sec"]) and speed.get("workers", 0) > 0 and speed["workers"] == want_w and 1 <= want_w <= cores
    pre1 = page.locator('#cosmo-search [data-k="cs-eta-pre"]').all_text_contents()
    pre1_ok = len(pre1) == 1 and "지난 실행 속도 기준 예상 약" in pre1[0]
    # 추천 제외 목록이 바뀌면 «낡은 결과»
    old0 = page.locator('#cosmo-search [data-k="cs-old"]').count()
    page.evaluate("() => { window.cosmoExcludeKey=CSR.rows[0].teams[0].keys[0]; EXCL.add(cosmoExcludeKey); renderCosmoSearch() }")
    old1 = page.locator('#cosmo-search [data-k="cs-old"]').count()
    page.evaluate("() => { EXCL.delete(cosmoExcludeKey); renderCosmoSearch() }")
    old2 = page.locator('#cosmo-search [data-k="cs-old"]').count()
    open_fold(page, 'cs-options')
    learned = page.locator('#cosmo-search [data-cs="learned"]')
    learned.uncheck()
    assert page.locator('#cosmo-search [data-k="cs-stale"]').count() == 1
    learned.check()
    assert page.locator('#cosmo-search [data-k="cs-stale"]').count() == 0
    # 난이도를 바꾸면 낡은 결과 경고
    page.select_option('#cosmo-search select[data-cs="level"]', "4")
    stale = page.locator('#cosmo-search [data-k="cs-stale"]').count()
    choose(page, "작전 (일반)", "36")
    hidden_after = not panel.is_visible()
    errs = list(ctx.errors)
    page.close()
    ok = (hidden_first and shown and has_btn == 1 and lvl == "3" and cancel_ok and rows == 3
          and state["bosses"] == state["expected"] and len(set(state["bosses"])) == 3 and len(set(names)) == 3
          and state["nkeys"] == 12 and state["uniq"] == 12 and state["sum"] > 0 and abs(state["sum"] - state["parts"]) < 1e-6
          and state["shown"] == str(round(state["sum"])) and state["level"] == 3 and state["phase"] == "done"
          and stale == 1 and hidden_after and not errs
          and pre0_ok and eta_run_ok and keep_btn and speed_ok and pre1_ok and (old0, old1, old2) == (0, 1, 0))
    return ok, "처음 숨김 %s / 코스모 표시 %s / 취소 %s / 표 %d줄 %s / 12명 중복 없음 %s / 합계 %s / 낡은 경고 %d / 숨김 %s / 오류 %s / 시작 전 안내 %s %s / 남은 시간 칸 %s %s / 취소 버튼 유지 %s / 속도 저장 %s / 낡은 결과 %s" % (
        hidden_first, shown, cancel_ok, rows, names, state["uniq"] == 12, state["sum"], stale, hidden_after, errs[:2],
        pre0_ok, pre0[:1], eta_run_ok, eta_run[:1], keep_btn, speed_ok, (old0, old1, old2))


def test_cosmo_retry(browser, ctx):
    """집중된 합성 점수 → 확대 성공 → 실제 직접 편성 버튼, 전 후보 겹침 → 이름·그웬 안내."""
    page = open_page(browser, ctx, raid_ui=True)
    page.select_option('#content', page.evaluate("String(contents.findIndex(c=>c.key==='cosmo'))"))
    settle(page)
    page.evaluate("""() => {
      const S=D.cosmoRaid.search;
      CSR.optLearned=false; // 기존 전수 재시도 전용 시험
      S.maxPool=13;S.minRole={};S.minPowerRatio=0;S.minFront=0;S.minDealer=0;
      S.screen={runs:1};S.rerank={keep:1,runs:2};S.combine={topTriples:2,show:2};S.final.runs=2;
      S.retry={keepMultipliers:[1,3,null],maxCandidatesPerBoss:100,maxRerankGames:600,maxTripleChecks:10000};
      const keys=CosmoSearch.poolAll(CosmoSearch.searchSettings(S,false),csProfile().results,R.filter(s=>!EXCL.has(s.key))).map(r=>r.key);
      window.retryTeams=[[0,1,2,3],[0,4,5,6],[0,7,8,9],[0,10,11,12],[4,5,6,7],[8,9,10,11]].map(t=>t.map(i=>keys[i]));
      window.retryName=BYKEY[keys[0]].name;window.retryHot=false;window.retryPosts=[];
      GuildSearch.combos=()=>retryHot?retryTeams.slice(0,4):retryTeams;
      window.Worker=class {
        terminate(){this.dead=true}
        postMessage(m){retryPosts.push(m);setTimeout(()=>{
          if(this.dead)return;
          for(const t of m.teams){const ks=t.party.units.map(u=>u.key),i=retryTeams.findIndex(t=>CosmoSearch.idOf(t)===CosmoSearch.idOf(ks));
            const v=100+(ks.includes(keys[0])?10000:0)+6-i;
            this.onmessage({data:{id:m.id,type:'team',key:t.key,result:{n:m.n_runs,clear:.5,prog:.5,progs:null,via:{},
              cosmo:{mean:v,top:v,frac:.5,clear:.5,n:m.n_runs}}}});
          }
          this.onmessage({data:{id:m.id,type:'done'}});
        },200)}
      };
    }""")
    open_fold(page, 'cs-options')
    page.select_option('#cosmo-search [data-cs=level]', '3')
    page.click('#cosmo-search [data-cs=start]')
    page.wait_for_function("CSR.phase==='run' && CSR.msg.startsWith('후보 확대')")
    assert '후보 확대' in page.locator('#cosmo-search [data-k=cs-prog]').inner_text()
    assert page.locator('#cosmo-search [data-k=cs-eta]').inner_text()
    page.wait_for_function("CSR.phase==='done' || CSR.phase==='err'")
    assert page.evaluate("CSR.phase==='done' && CSR.attempts.length===3 && CSR.attempts[0].triples===0"), page.evaluate('CSR.msg')
    assert page.evaluate("new Set(CSR.rows[0].teams.flatMap(t=>t.keys)).size===12 && CSR.rows[0].sum>0")
    assert page.evaluate("(() => {const ks=retryPosts.filter(m=>m.seed===3).flatMap(m=>m.teams.map(t=>t.key));return ks.length===18 && new Set(ks).size===18})()")
    page.evaluate('window.retryResult=CSR.rows[0]')
    page.locator('#cosmo-search [data-k=cs-best] [data-cs=edit]').click()
    assert page.locator('#cosmo-direct-panel').is_visible()
    assert page.evaluate('JSON.stringify(CDIRECT.state)===JSON.stringify(CosmoDirect.fromSearch(retryResult,cdSeason()))')
    assert page.evaluate('JSON.stringify(LS.get(CosmoDirect.STORAGE_KEY))===JSON.stringify(CosmoDirect.storage(CDIRECT.state))')
    page.evaluate("retryHot=true;directNavigate('reco');renderCosmoSearch()")
    page.click('#cosmo-search [data-cs=start]')
    page.wait_for_function("CSR.phase==='err'")
    message = page.locator('#cosmo-search [data-k=cs-err]').inner_text()
    assert page.evaluate('retryName') in message and '대신 쓸 구원자' in message and '난이도를 낮춰' in message
    assert page.evaluate("CSR.errorCause==='empty'")
    assert page.locator('#cosmo-search [data-k=cs-err] img').count() > 0
    assert not ctx.errors, ctx.errors
    page.close()
    return True, '확대 2회·12명 중복 없음·18 job 재사용·진행/ETA·직접 편성 저장·실패 이름/그웬'


def test_cosmo_auto_level(browser, ctx):
    """코스모 난이도 «자동»(기본값) 실제 화면 경로: 기본 선택이 자동이고, 끝까지 돌아 오류 없이 «점수가 가장 높은 난이도»가 표시됨.
    (2026-11-08: 화면이 levelMax 를 안 넘겨 35분 계산 뒤 오류가 난 사고 — 시험이 화면 호출을 안 거쳐 놓쳤음)"""
    ctx.errors.clear()
    page = open_page(browser, ctx, raid_ui=True)
    page.select_option("#content", label=next(l for l in page.eval_on_selector_all("#content option", "o => o.map(x => x.textContent)") if l.startswith("코스모 게이트(시즌")))
    settle(page)
    page.evaluate("""() => {const S=D.cosmoRaid.search;S.maxPool=12;const pool=CosmoSearch.poolAll(CosmoSearch.searchSettings(S,false),csProfile().results,R);for(const r of R)if(!pool.some(x=>x.key===r.key))EXCL.add(r.key);S.screen.runs=1;S.rerank.keep=Number.MAX_SAFE_INTEGER;S.rerank.runs=2;S.combine.topTriples=3;S.final.runs=2;S.auto.probeRuns=1;try{localStorage.removeItem('pn.cosmo.speed.v2')}catch(e){}}""")
    default_auto = page.eval_on_selector('#cosmo-search select[data-cs="level"]', "s => s.value") == "-1"
    page.click('#cosmo-search button[data-cs="start"]')
    page.wait_for_selector('#cosmo-search [data-k="cs-table"], #cosmo-search [data-k="cs-err"]', timeout=300000)
    err_txt = page.locator('#cosmo-search [data-k="cs-err"]').all_text_contents()
    assert not err_txt, err_txt
    info = page.locator('#cosmo-search [data-k="cs-level"]').all_text_contents()
    lv = page.evaluate("() => [CSR.level, CSR.reqLevel, (CSR.probe || []).length, D.cosmoRaid.levelMax, CSR.rows[0].teams.map(t => t.level)]")
    stale = page.locator('#cosmo-search [data-k="cs-stale"]').count()
    # 기존 추천 양식: 보스마다 카드 4장(전열 2·후열 2), 리더 왕관 1개, 난이도 표시, 브레이크 스킬 줄
    shape = page.evaluate("""() => [...document.querySelectorAll('#cosmo-search [data-k="cs-best"] [data-k="cs-team"]')].map(b => ({
      cards: b.querySelectorAll('.gc').length, front: b.querySelectorAll('.slotlbl.front').length, back: b.querySelectorAll('.slotlbl.back').length,
      crown: b.querySelectorAll('.crown').length, imgs: b.querySelectorAll('.gc img, .gc .fallback').length, bbar: b.querySelectorAll('.bbar').length,
      lvtxt: (b.querySelector('.cs-lv') || {}).textContent || ''}))""")
    shape_ok = len(shape) == 3 and all(x["cards"] == 4 and x["front"] == 2 and x["back"] == 2 and x["crown"] == 1 and x["bbar"] == 1 and x["imgs"] >= 4 and x["lvtxt"].startswith("난이도 ") for x in shape)
    ok = (default_auto and len(info) == 1 and "보스마다" in info[0] and lv[1] == -1 and lv[0] is None and lv[2] == lv[3] + 1 and all(0 <= x <= lv[3] for x in lv[4])
          and shape_ok and stale == 0 and not ctx.errors)
    return ok, "기본 자동 %s / 안내 %s / 보스별 난이도 %s 요청 %s 비교 %d개(최대 %s) / 카드 양식 %s %s / 낡은 경고 %d / 오류 %s" % (default_auto, info[:1], lv[4], lv[1], lv[2], lv[3], shape_ok, shape[:1], stale, ctx.errors[:2])


def guide_layout_audit(page):
    """Visible mobile content, real element bounds and WCAG relative luminance."""
    audit = page.evaluate('''() => {
      const g=document.querySelector('#growth-result'),summary=g.querySelector('[data-k="growth-summary"]'),
        slot=g.querySelector('[data-k="growth-slot-summary"] #star-link-result'),best=g.querySelector('[data-k="growth-best"]'),
        badge=g.querySelector('.assumed-card .card>.assumed-label'),info=g.querySelector('.assumed-card .cinfo');
      const visible=e=>!!e.getClientRects().length&&e.checkVisibility();
      const lum=rgb=>rgb.match(/[\\d.]+/g).slice(0,3).map(Number).map(x=>{x/=255;return x<=.04045?x/12.92:((x+.055)/1.055)**2.4})
        .reduce((s,x,i)=>s+x*[.2126,.7152,.0722][i],0);
      const contrast=(a,b)=>{const x=lum(a),y=lum(b);return (Math.max(x,y)+.05)/(Math.min(x,y)+.05)};
      const bs=badge&&getComputedStyle(badge),cs=badge&&getComputedStyle(badge.closest('.card'));
      return {summary:summary?.textContent,first:summary===g.firstElementChild,
        slotBefore:!!slot&&slot.getBoundingClientRect().top<best.getBoundingClientRect().top,
        badgeHeight:badge?.getBoundingClientRect().height,badgeClear:!!badge&&badge.getBoundingClientRect().bottom<info.getBoundingClientRect().top,
        rows:[...g.querySelectorAll('[data-growth-key]')].filter(visible).length,
        names:[...g.querySelectorAll('[data-growth-key]>td:first-child>b')].filter(visible).every(e=>e.getBoundingClientRect().height<25),
        height:g.getBoundingClientRect().height,overflow:document.documentElement.scrollWidth>innerWidth,
        textContrast:bs&&contrast(bs.color,bs.backgroundColor),borderContrast:cs&&contrast(cs.borderTopColor,cs.backgroundColor)};
    }''')
    assert audit['summary'] and audit['first'], ('B6', audit)
    assert audit['slotBefore'], ('B3', audit)
    assert audit['badgeHeight'] <= 24 and audit['badgeClear'], ('B1', audit)
    assert audit['rows'] <= 5 and audit['names'] and audit['height'] < 2600 and not audit['overflow'], ('B2', audit)
    assert audit['textContrast'] >= 4.5 and audit['borderContrast'] >= 3, audit
    return audit


def growth_control_audit(page, home=False, enabled=True):
    assert page.locator('#assume-growth').count() == 1
    assert page.locator('#mi-panel #assume-growth, .mi-assume').count() == 0
    host = '#growth-control-home' if home else '#reco-actions'
    assert page.locator(host + ' #assume-growth').count() == 1
    assert page.locator('#assume-growth').is_visible() == page.locator('#out').is_visible()
    assert page.locator('#assume-growth').is_enabled() == enabled
    assert page.locator('#growth-requires-info').evaluate('e=>e.hidden') == enabled
    boxes = page.evaluate('''host => {
      const elements=[...document.querySelectorAll(host+' button, '+host+' #growth-control label, '+host+' #growth-control .tag')]
        .filter(e=>e.getBoundingClientRect().width);
      const rects=elements.map(e=>{const r=e.getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom};});
      return {width:innerWidth,scroll:document.documentElement.scrollWidth,rects};
    }''', host)
    assert boxes['scroll'] <= boxes['width'] + 1, boxes
    for i, a in enumerate(boxes['rects']):
        assert 0 <= a['left'] < a['right'] <= boxes['width'] + 1, boxes
        for b in boxes['rects'][i + 1:]:
            assert min(a['right'], b['right']) <= max(a['left'], b['left']) + 1 or \
                min(a['bottom'], b['bottom']) <= max(a['top'], b['top']) + 1, boxes


def growth_settings_collapsed(page):
    assert not page.locator('#growth-settings').evaluate('(e)=>e.open')
    assert page.locator('#assume-owned').count() == 0
    assert not page.locator('#growth-settings .ux-help').is_visible()


def test_growth_controls(browser, ctx):
    page = open_page(browser, ctx, query='?auto=0', info=None, wait=False,
                     viewport={'width': 390, 'height': 844})
    growth_control_audit(page, home=True, enabled=False)
    page.click('#tab-info')
    settle(page)
    growth_settings_collapsed(page)
    assert page.locator('#growth-settings-summary').is_visible()
    # Prove the audits catch a duplicate old switch, a missing gate, and exposed settings.
    for mutation, restore, audit in [
        ("$('mi-panel').append($('assume-growth').cloneNode())", "document.querySelector('#mi-panel #assume-growth').remove()",
         lambda: growth_control_audit(page, home=True, enabled=False)),
        ("$('assume-growth').disabled=false", "$('assume-growth').disabled=true",
         lambda: growth_control_audit(page, home=True, enabled=False)),
        ("$('growth-settings').open=true", "$('growth-settings').open=false",
         lambda: growth_settings_collapsed(page)),
    ]:
        page.evaluate('() => {' + mutation + '}')
        try:
            try:
                audit()
            except AssertionError:
                pass
            else:
                raise AssertionError('growth control mutation escaped: ' + mutation)
        finally:
            page.evaluate('() => {' + restore + '}')
    page.evaluate('(info)=>miApply(info)', load_json(SYNTH))
    wait_myinfo(page)
    settle(page)
    page.click('#tab-reco')
    choose(page, '작전 (일반)', 'SECTOR 1-3')
    growth_control_audit(page)
    page.check('#assume-growth')
    assert page.evaluate("LS.get('growth.options').growth")
    page.click('#tab-info')
    page.click('#growth-settings-summary')
    assert page.locator('#assume-owned').count() == 0
    assert page.locator('#growth-settings .ux-help').is_visible()
    assert page.evaluate('growthOptions().owned===false')
    page.click('#tab-reco')
    for width, height, name in [(1280, 900, 'desktop'), (390, 844, 'mobile')]:
        page.set_viewport_size({'width': width, 'height': height})
        growth_control_audit(page)
        page.screenshot(path=os.path.join(ctx.shots, 'growth_controls_' + name + '.png'), full_page=True)
    # The stored shape predates the move; retain its checkbox and target selection on reload.
    saved = page.evaluate("localStorage.getItem('pn.growth.options')")
    page.reload()
    wait_myinfo(page)
    settle(page)
    growth_control_audit(page)
    assert page.locator('#assume-growth').is_checked()
    assert page.locator('#assume-owned').count() == 0
    assert page.evaluate("localStorage.getItem('pn.growth.options')") == saved
    assert page.evaluate("new URL(shareUrl()).searchParams.get('ag')==='1' && new URL(shareUrl()).searchParams.get('ao')==='0'")
    # Shared query overrides the old local options without persisting either control.
    page.goto(ctx.base + '/index.html?auto=0&pm=reco&ag=0&ao=1')
    wait_myinfo(page)
    settle(page)
    assert not page.locator('#assume-growth').is_checked()
    assert page.locator('#assume-owned').count() == 0
    assert page.evaluate('growthOptions().owned===false')
    assert page.evaluate("localStorage.getItem('pn.growth.options')") == saved
    page.evaluate('(info)=>miApply(info,{shared:true})', load_json(SYNTH))
    settle(page)
    page.check('#assume-growth')
    page.click('#tab-info')
    page.click('#growth-settings-summary')
    assert page.evaluate('growthOptions().owned===false')
    page.click('#tab-reco')
    page.uncheck('#assume-growth')
    growth_settings_collapsed(page)
    assert page.evaluate("localStorage.getItem('pn.growth.options')") == saved
    page.evaluate('MI.shared=false')
    page.check('#assume-growth')
    page.click('#tab-info')
    page.click('#mi-menu > summary')
    page.once('dialog', lambda d: d.accept())
    page.click('#mi-panel-clear')
    settle(page)
    growth_control_audit(page, home=True, enabled=False)
    growth_settings_collapsed(page)
    assert page.locator('#assume-growth').is_checked(), 'clearing account must retain the saved preference'
    assert not ctx.errors, ctx.errors
    return True, '버튼 옆 단일 스위치·내 정보 필요·설정 접기·저장/공유·390px·결함 주입 3종'


def overwrite_account(page, legacy=False, corridor=False):
    page.evaluate('''async ({legacy,corridor}) => {
      const info=structuredClone(MI.info);
      for(const k of Object.keys(MI.growth.tactics))info.tactics.groups[k]={level:0,attack:0,defense:0,hp:0};
      if(corridor){const keys=R.filter(s=>s.el==='moon'&&MI.growth.assumed.units[s.key]).slice(0,5).map(s=>s.key);
        info.units=keys.map(k=>MyInfoReco.assume(k,{...info,units:[]},MI.growth).unit);}
      info.star_link={unlocked:true,level:240,source:[],slots:[]};info.star_link_level=240;
      for(const u of info.units){u.level=1;u.equip=[];u.skills={basic:1,special:1,ultimate:1,passive:1};
        u.resonance=0;u.gauntlet.journey=[0,0,0,0,0];u.gauntlet.potentials=[];}
      if(legacy){delete info.star_link;info.units.forEach(u=>delete u.level);}
      await miApply(info);await new Promise(resolve=>setTimeout(resolve,200));window.overwriteOriginal=JSON.stringify(MI.info);
      $('assume-growth').checked=true;condChanged();showReco();
    }''', dict(legacy=legacy, corridor=corridor))


def assert_growth_no_slot_plan(page):
    assert page.locator('#growth-result [data-k="growth-slot-chip"], #growth-result [data-k="growth-slot-plan"]').count() == 0
    text = page.locator('#growth-result').text_content()
    assert not any(label in text for label in ['칸 부족', '빈 슬롯', '등록 계획', '넣기', '빼고', '배정 필요', '후순위', '교체 쿨다운'])


def overwrite_audit(page, require_card=False):
    page.wait_for_function("GROW.phase==='done'||GROW.phase==='error'", timeout=240000)
    assert page.evaluate('GROW.phase') == 'done', page.evaluate('GROW.errors')
    assert page.evaluate('''() => {const r=GROW.result;return r&&r.runs>0&&r.best?.prog>0&&
      JSON.stringify(MI.info)===overwriteOriginal && r.snapshot.info!==MI.info &&
      r.team.party.units.every(u=>u.stats_final&&u.build==='none');}''')
    assert page.evaluate('''() => GROW.result.snapshot.info.units.every(u=>{
      const old=MI.info.units.find(x=>x.id===u.id);return old&&old.skills.passive===u.skills.passive;})''')
    assert page.locator('#growth-result .assumed-missing, #growth-result [data-assumed="assumed"]').count() == 0
    assert page.locator('#out > [data-party="1"]').count() == 1
    assert page.locator('[data-k="growth-table"], [data-k="growth-contributions"]').count() == 0
    visible = page.evaluate('growthBetter(GROW.result.kind,GROW.result.baseline,GROW.result.best)')
    assert page.locator('#growth-result:not([data-state="none"])').count() == int(visible)
    assert page.locator('#growth-result [data-k="growth-none"]').count() == int(not visible)
    if require_card:
        assert visible, page.evaluate('({baseline:GROW.result.baseline,best:GROW.result.best})')
    if visible:
        result_tabs_audit(page)
        page.click('#result-tab-growth')
        result_tabs_audit(page, 'growth')
        assert_growth_no_slot_plan(page)
        assert page.evaluate("$('growth-result').compareDocumentPosition(document.querySelector('#out > [data-party]')) & Node.DOCUMENT_POSITION_PRECEDING")
        assert page.locator('#growth-result .assumed-card').count() > 0
        assert '키워야 함' in page.inner_text('#growth-result')
        assert page.evaluate('''() => [...document.querySelectorAll('#growth-result .assumed-card')].every(el=>{
          const a=GROW.result.snapshot.changes[el.dataset.key],fields=growthDisplay(a).fields.filter(f=>f.delta!==0);
          const row=[...document.querySelectorAll('#growth-result .growth-task-row')].find(r=>r.dataset.key===el.dataset.key);
          return fields.length===(row?.querySelectorAll('[data-growth-field]').length||0)&&fields.every(f=>row.textContent.includes(f.label));})''')
    assert not page.locator('#out > [data-party="1"] .assumed-card').count()
    assert page.evaluate("Object.values(LS.get('growth.history')||{}).every(h=>h.historyVersion===GrowthGuide.HISTORY_VERSION)"), 'whole-account summaries use a separate history version'
    return visible


def result_tabs_audit(page, selected='now'):
    tabs = page.locator('#result-tabs')
    assert tabs.is_visible()
    assert tabs.get_attribute('role') == 'tablist'
    assert tabs.locator('[role="tab"]').count() == 2
    assert tabs.locator('[aria-selected="true"]').get_attribute('data-result-tab') == selected
    assert page.evaluate('''selected => ['now','growth'].every(key=>{
      const b=$('result-tab-'+key),p=$(b.getAttribute('aria-controls'));
      return p&&p.getAttribute('role')==='tabpanel'&&p.getAttribute('aria-labelledby')===b.id&&
        p.checkVisibility()===(key===selected);
    })''', selected), 'exactly the selected result panel must be visible'
    assert page.evaluate('''selected => {const b=$('result-tab-'+selected),p=$(b.getAttribute('aria-controls')),
      gap=p.getBoundingClientRect().top-$('result-tabs').getBoundingClientRect().bottom;return gap>=0&&gap<=17;}''', selected), 'selected card must be directly below the tabs'
    assert page.evaluate('''() => {const tabs=$('result-tabs'),r=tabs.getBoundingClientRect(),
      parent=tabs.parentElement.getBoundingClientRect(),buttons=[...tabs.children].map(b=>b.getBoundingClientRect());
      return Math.abs(buttons[0].width-buttons[1].width)<1&&Math.abs(buttons[0].right-buttons[1].left)<1&&
        r.left>=0&&r.right<=innerWidth&&Math.abs(r.width-parent.width)<2&&document.documentElement.scrollWidth<=innerWidth;
    }'''), 'two equal tabs must fill the available width without overflow'


def test_assumed_growth(browser, ctx):
    page = open_page(browser, ctx, info=SYNTH)
    choose(page, '작전 (일반)', 'SECTOR 15-3')
    overwrite_account(page)
    overwrite_audit(page, require_card=True)
    first_party = "document.querySelector('.party').dataset.party==='1'"
    assert page.evaluate(first_party), 'the ranking panel must not shadow party-card selectors'
    page.evaluate("$('growth-priority').classList.add('party')")
    try:
        assert not page.evaluate(first_party), 'selector-collision mutation must be detected'
    finally:
        page.evaluate("$('growth-priority').classList.remove('party')")
    assert page.locator('#growth-result [data-growth-field="level"]').count() == 4
    # A reintroduced registration instruction must fail even without the old selectors.
    page.evaluate("$('growth-result').insertAdjacentHTML('beforeend','<p id=slot-plan-mutation>빈 슬롯에 등록</p>')")
    try:
        try:
            assert_growth_no_slot_plan(page)
        except AssertionError:
            pass
        else:
            raise AssertionError('slot-plan mutation survived')
    finally:
        page.locator('#slot-plan-mutation').evaluate('(el)=>el.remove()')
    assert_growth_no_slot_plan(page)
    page.click('#tab-info')
    page.wait_for_selector('#growth-priority [data-k="growth-rank-row"]')
    assert page.locator('#growth-priority > [data-k="growth-rank-row"]').count() == 4
    assert '1개 콘텐츠' in page.inner_text('#growth-priority')
    page.set_viewport_size({'width': 1366, 'height': 1000})
    page.screenshot(path=os.path.join(ctx.shots, 'next_desktop.png'), full_page=True)
    page.set_viewport_size({'width': 390, 'height': 844})
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
    page.locator('#growth-priority').screenshot(path=os.path.join(ctx.shots, 'next_mobile.png'))
    page.click('#tab-reco')
    assert_growth_no_slot_plan(page)
    assert page.locator('#growth-result [data-growth-field="level"]').first.is_visible()
    before = page.locator('#out > [data-party="1"]').get_attribute('data-team')
    for value in ['GROW.result.baseline.clear', 'Math.max(0,GROW.result.baseline.clear-.1)']:
        page.evaluate('window.savedClear=GROW.result.best.clear;GROW.result.best.clear='+value+';growthPaint()')
        assert page.get_attribute('#growth-result', 'data-state') == 'none'
        none = page.inner_text('#growth-result [data-k="growth-none"]')
        assert ('찾지 못했음' in none or '깨지 못했음' in none or '100%' in none or '올릴 항목이 없음' in none), none
        page.locator('#growth-result').screenshot(path=os.path.join(ctx.shots, 'growth_none_mobile.png'))
        assert page.locator('#growth-result .assumed-card').count() == 0
        assert page.locator('#result-tabs [role="tab"]').count() == 2   # 없음이어도 탭 유지
        page.evaluate('GROW.result.best.clear=savedClear;growthPaint()')
    page.click('#result-tab-growth')
    page.set_viewport_size({'width': 1366, 'height': 1000})
    page.screenshot(path=os.path.join(ctx.shots, 'overwrite_desktop.png'), full_page=True)
    page.locator('#growth-result').screenshot(path=os.path.join(ctx.shots, 'grow_th_d.png'))
    page.set_viewport_size({'width': 390, 'height': 844})
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
    page.locator('#growth-result').scroll_into_view_if_needed()
    settle(page)
    assert page.locator('#growth-result .assumed-card').first.is_visible()
    assert page.evaluate('''() => [...document.querySelectorAll('#growth-result .card')].every(card=>{
      const badge=card.querySelector('.assumed-label'),info=card.querySelector('.cinfo');
      return !badge||badge.getBoundingClientRect().bottom<info.getBoundingClientRect().top;})''')
    page.locator('#growth-result').screenshot(path=os.path.join(ctx.shots, 'overwrite_mobile.png'))
    page.locator('#growth-result').screenshot(path=os.path.join(ctx.shots, 'grow_th_m.png'))
    assert page.locator('#out > [data-party="1"]').get_attribute('data-team') == before
    # Selecting an alternate current-account card updates the grown comparison too.
    alternate = page.locator('button[data-pick="1"]').first
    assert alternate.count()
    selected_key = alternate.get_attribute('data-key')
    expected = page.evaluate('''key => {
      const st=cur[$('stage').value],t=LASTQ[1].all.find(t=>t.keys.slice().sort().join(',')===key);
      return (SIMQ.res[simSig(st,t)]||{clear:0}).clear;
    }''', selected_key)
    page.click('#result-tab-now')
    alternate.click()
    assert page.locator('#out > [data-party="1"]').get_attribute('data-team') == selected_key
    assert page.evaluate('GROW.result.baseline.clear') == expected
    page.locator(f'button[data-pick="1"][data-key="{before}"]').click()
    assert page.locator('#out > [data-party="1"]').get_attribute('data-team') == before
    shared = page.evaluate('''async () => {const u=new URL(miSendUrl(await MyInfoImport.toHash(MI.info)));
      const info=await MyInfoImport.fromHash(u.hash.replace('#shared=','#myinfo='));return JSON.stringify(info)===overwriteOriginal;}''')
    assert shared
    # A pending background pass is canceled without touching the owned card.
    page.evaluate('''() => {window.realEvaluate=growthEvaluate;growthEvaluate=()=>new Promise(resolve=>{GROW.stop=()=>resolve({});});
      growthCancel();growthStart(contents[$('content').value],cur[$('stage').value]);}''')
    page.wait_for_function("GROW.phase==='running'&&!!GROW.stop")
    result_tabs_audit(page)
    assert '계산 중' in page.inner_text('#result-tab-growth')
    page.click('#result-tab-growth')
    page.click('[data-growth-cancel]')
    assert '계산을 끝내지 못했음' in page.inner_text('#growth-result')
    assert '미완료' in page.inner_text('#result-tab-growth')
    result_tabs_audit(page, 'growth')
    assert page.locator('#out > [data-party="1"]').get_attribute('data-team') == before
    page.evaluate('() => {growthEvaluate=realEvaluate;}')
    # Reconstruct signatures from current data/engine after a real refresh.
    saved_history = page.evaluate("JSON.stringify(LS.get('growth.history'))")
    page.evaluate("LS.set('growth.options',growthOptions())")
    page.reload()
    wait_myinfo(page)
    settle(page)
    page.click('#tab-info')
    page.wait_for_selector('#growth-priority [data-k="growth-rank-row"]')
    assert page.evaluate("JSON.stringify(LS.get('growth.history'))") == saved_history
    # A shared account may show session summaries but cannot overwrite local history.
    page.evaluate('''async () => {
      await miApply(structuredClone(MI.info),{shared:true});
      const old=Object.values(LS.get('growth.history'))[0];
      GrowthGuide.save(LS,MI.shared,{...old,content:'op/shared',at:Date.now()});
    }''')
    assert page.evaluate("JSON.stringify(LS.get('growth.history'))") == saved_history
    page.evaluate('MI.shared=false')
    page.click('#mi-menu > summary')
    page.once('dialog', lambda d: d.accept())
    page.click('#mi-panel-clear')
    assert not page.evaluate("LS.get('growth.history')")
    assert not page.locator('#growth-priority').is_visible()
    assert not ctx.errors, ctx.errors
    return True, '작전 실제 작업자 · 원본 불변 · 같은/낮은 결과 숨김 · 취소 · 390px · 하단 보조 카드'


def test_assumed_legacy(browser, ctx):
    page = open_page(browser, ctx, info=SYNTH)
    choose(page, '작전 (일반)', 'SECTOR 1-3')
    overwrite_account(page, legacy=True)
    overwrite_audit(page)
    assert page.evaluate("Object.values(GROW.result.snapshot.changes).every(x=>!x.changedFields.includes('level'))")
    assert not ctx.errors, ctx.errors
    return True, '옛 형식 레벨 유지 · 나머지 목표 육성 · 원본 불변'


def test_assumed_corridor(browser, ctx):
    page = open_page(browser, ctx, info=SYNTH)
    page.select_option('#content', value=page.evaluate("String(contents.findIndex(c=>c.key==='clo'))"))
    settle(page)
    page.click('#optbox > summary')
    if not page.locator('#filters').evaluate('e=>e.open'):
        page.click('#filters > summary')
    assert page.locator('#tab').count() == 0
    page.fill('#q', '달 100')
    page.click('#optbox > summary')
    settle(page)
    page.select_option('#stage', value=page.evaluate("String(cur.findIndex(s=>s.name==='FLOOR 100'))"))
    settle(page)
    overwrite_account(page, corridor=True)
    overwrite_audit(page)
    assert page.evaluate("GROW.result.team.party.units.every(u=>BYKEY[u.key].el==='moon')")
    assert not ctx.errors, ctx.errors
    return True, '달 회랑 100 실제 작업자 · 속성 제한 · 계정 전체 덮어쓰기'


def test_star_link_slots(browser, ctx):
    """Real workers, eight invented saviors including one unsupported, two slots."""
    page = open_page(browser, ctx, info=SYNTH)
    choose(page, '작전 (일반)', 'SECTOR 15-3')
    page.evaluate('''async () => {
      const info=structuredClone(MI.info);info.star_link_level=240;
      for(const k of Object.keys(MI.growth.tactics))info.tactics.groups[k]={level:0,attack:0,defense:0,hp:0};
      const keys=['luna','dana','muriel','elisa','emily','bell','scarlet','gwen'];
      info.units=keys.map(key=>{const u=MyInfoReco.assume(key,{...info,units:[]},MI.growth).unit;
        u.level=key==='scarlet'?82:240;
        if(key!=='scarlet'){u.equip=[];u.gauntlet.journey=[0,0,0,0,0];u.gauntlet.potentials=[];
          u.skills={basic:1,special:1,ultimate:1,passive:1};u.resonance=0;}return u;});
      delete info.units[7].gauntlet;info.units[7].level=82;
      info.star_link={unlocked:true,level:240,source:info.units.slice(0,4).map(u=>u.id),slots:info.units.slice(4,6).map((u,index)=>({index,id:u.id}))};
      await miApply(info);window.slotOriginal=JSON.stringify(MI.info);showReco();
    }''')
    settle(page)
    wait_sim_done(page)
    page.wait_for_selector('#star-link-result')
    if not page.locator('#star-link-result').evaluate('e=>e.open'):
        page.click('#star-link-result > summary')
    page.wait_for_selector('[data-slot-start]:not([disabled])')
    assert page.evaluate('SLOT.contexts.size') == 1
    # Replay A's candidate generation while the page globals represent another content.
    assert page.evaluate('''async () => {
      const c=[...SLOT.contexts.values()][0],profile=miProfile(),key='scarlet',old=[GIMACT,SBACT,DMW];
      const run=()=>growthCandidates(c.c,c.st,()=>true,Date.now()+10000,{original:profile,profile,qi:c.qi,
        scoring:c.scoring,targets:[{key,kind:'slot'}]});
      const project=r=>JSON.stringify(r.map(t=>t.candidates.map(j=>({party:j.party,v:j.t.v}))));
      const a=project(await run());GIMACT=[];SBACT=[];DMW=[1,999];
      try{const b=project(await run());return a===b&&DMW[1]===999;}finally{[GIMACT,SBACT,DMW]=old;}
    }''')
    # Controlled evaluator isolates the fixed200 contract and common candidate sets.
    assert page.evaluate('''async () => {
      const context={...[...SLOT.contexts.values()][0]},referenceInfo=structuredClone(MI.info),info=structuredClone(MI.info);
      info.star_link.slots[0].id=MI.growth.assumed.units.scarlet.uid;
      context.c={...context.c,key:'rush'};
      const original=growthEvaluate,seen=[];
      growthEvaluate=async(jobs,n)=>{seen.push(jobs);return Object.fromEntries(jobs.map((j,i)=>[j.id,
        {clear:i%2?.9:.5,n,prog:.9,progs:Array(n).fill(.9),via:{},ttk:10}]));};
      try{const r=await slotEvaluateState({info,referenceInfo,context,focus:[info.star_link.slots[0].id],remaining:3000,deadline:Date.now()+10000},GROW.id);
        return r.metric.clear===r.controlMetric.clear&&r.runs>0&&seen.every(jobs=>jobs.every(j=>j.id.startsWith('0|')));
      }finally{growthEvaluate=original;}
    }''')
    if os.environ.get('PN_DISABLE_SLOT') == '1':
        page.evaluate('() => {StarLink.search=async p=>({initial:p.info.star_link.slots.map(s=>s.id),slots:p.info.star_link.slots.map(s=>s.id),swaps:[],diagnostics:[],rows:[],runs:0,ms:0,pairs:0,limited:false});}')
    stored = page.evaluate('JSON.stringify({...localStorage})')
    page.click('[data-slot-start]')
    page.wait_for_function("SLOT.phase==='done'||SLOT.phase==='error'", timeout=180000)
    assert page.evaluate("SLOT.phase") == 'done', page.evaluate('SLOT.msg')
    assert page.evaluate("SLOT.excluded.length===1 && SLOT.excluded[0].reason.includes('gauntlet')")
    assert page.locator('[data-k="slot-excluded"]').count() == 1
    r = page.evaluate('''() => ({...SLOT.result,original:JSON.stringify(MI.info)===window.slotOriginal,
      example:document.querySelector('[data-k="slot-swap"]')?.textContent,
      contexts:[...SLOT.contexts.keys()]})''')
    assert len(r['slots']) == 2 and r['swaps'] and r['runs'] > 0 and r['runs'] <= 12000, r
    assert r['original'] and all(x['prog'] > 0 for x in r['baseline'].values()), r
    assert '스칼렛' in r['example'] and '넣기:' in r['example'] and '빼기:' in r['example'], r
    assert '교체 쿨다운 있음' in page.inner_text('[data-k="slot-cooldown"]')
    assert page.evaluate('JSON.stringify({...localStorage})') == stored
    assert len(r['contexts']) == 1 and 'SECTOR 15-3' in r['contexts'][0]
    page.screenshot(path=os.path.join(ctx.shots, 'star_link_slots.png'), full_page=True)
    with open(os.path.join(ctx.shots, 'star_link_measurement.json'), 'w', encoding='utf8') as f:
        json.dump(r, f, ensure_ascii=False, indent=2)
    # Shared mode preserves local account and option storage, including a completed slot run.
    page.evaluate('MI.shared=true')
    page.click('[data-slot-start]')
    page.wait_for_function("SLOT.phase==='done'||SLOT.phase==='error'", timeout=180000)
    assert page.evaluate("SLOT.phase==='done' && SLOT.result.swaps.length>0")
    assert page.evaluate('JSON.stringify({...localStorage})') == stored
    page.click('#tab-reco')
    page.check('#assume-growth')
    assert page.evaluate('JSON.stringify({...localStorage})') == stored
    page.uncheck('#assume-growth')
    # Legacy imports must not expose a slot panel or silently recommend more slots.
    page.evaluate('''async () => {MI.shared=false;const old=structuredClone(MI.info);delete old.star_link;
      old.units.forEach(u=>delete u.level);await miApply(old);showReco();}''')
    settle(page)
    page.click('#tab-reco')
    # Import starts a new owned simulation; its progress view precedes slot UI.
    wait_sim_done(page)
    page.wait_for_selector('[data-k="slot-unavailable"]')
    assert page.locator('[data-k="slot-panel"]').count() == 0
    assert '다시 불러오기 필요' in page.inner_text('[data-k="slot-unavailable"]')
    assert not ctx.errors, ctx.errors
    return True, '합성 슬롯: %.1f초 / %d판 / %s' % (r['ms']/1000, r['runs'], r['example'])


def test_growth_stage23(browser, ctx):
    """Legacy guild/cosmo growth tabs: same search for both accounts, results from input stats."""
    page = open_page(browser, ctx, info=SYNTH, raid_ui=True, setup=lambda pg: pg.clock.install())
    page.evaluate('''async () => {
      const now=Date.now(),start=new Date(now-10000).toISOString();
      Object.assign(D.guild.season,{start,end:new Date(now+3600000).toISOString()});
      D.cosmoRaid.seasonPeriod={start,end:new Date(now+7200000).toISOString()};
      history.replaceState(null,'','?auto=0');seasonRefresh();
      const info=structuredClone(MI.info);
      for(const k of Object.keys(MI.growth.tactics))info.tactics.groups[k]={level:0,attack:0,defense:0,hp:0};
      const keys=R.filter(s=>MI.growth.assumed.units[s.key]&&!D.guild.search.excluded.includes(s.key)).slice(0,12).map(s=>s.key);
      window.stage23Keys=keys;
      info.units=keys.map(k=>{const u=MyInfoReco.assume(k,{...info,units:[]},MI.growth).unit;
        return {...u,level:1,equip:[],skills:{basic:1,special:1,ultimate:1,passive:1},resonance:0,
          gauntlet:{journey:[0,0,0,0,0],potentials:[],blessings:[],level:0}};});
      info.star_link={unlocked:true,level:240,source:[],slots:[]};info.star_link_level=240;
      await miApply(info);window.stage23Original=JSON.stringify(MI.info);
      window.stage23Version=(await fetch('sim/manifest.json').then(r=>r.json())).ver;
      window.stage23Requests=[];window.stage23Active=0;window.stage23Peak=0;
      window.stage23SpeedWrites=[];const savedSet=LS.set;
      LS.set=(key,value)=>{if(key==='cosmo.speed.v2')stage23SpeedWrites.push({grown:SIMQ.busy==='growth',value});return savedSet(key,value);};
      window.Worker=class {
        constructor(){stage23Peak=Math.max(stage23Peak,++stage23Active);}
        postMessage(req){stage23Requests.push(req);if(window.stage23Hold)return;setTimeout(()=>{
          if(this.dead)return;
          for(const t of req.teams){const value=Math.min(.95,.5+t.party.units.reduce((a,u)=>a+u.stats_override.atk,0)/100000);
            const bi=D.cosmoRaid.bosses.findIndex(b=>b.key===t.options?.cosmo_raid?.boss),wanted=stage23Keys.slice(bi*4,bi*4+4),
              score=Math.round(value*1000)+t.party.units.filter(u=>wanted.includes(u.key)).length*1000;
            const result={ver:stage23Version,n:req.n_runs,clear:0,prog:value,progs:Array(req.n_runs).fill(value),via:{trigger:1},
              guild:{seasonId:D.guild.season.id,base_scores:Array(req.n_runs).fill(Math.round(value*1000))},
              cosmo:{top:score,mean:score,n:req.n_runs,clear:0,frac:value}};
            this.onmessage({data:{id:req.id,type:'team',key:t.key,result}});
          }this.onmessage({data:{id:req.id,type:'done'}});
        },0);}
        terminate(){if(!this.dead){this.dead=true;stage23Active--;}}
      };
      const S=D.guild.search;Object.assign(S,{preset:'legacy',poolSize:5,minPowerRatio:0,minRole:{},minFront:0,minDealer:0,screen2:{keep:3,runs:2},finalists:2});
      S.screen.runs=2;S.final.runs=2;S.final.levels=[0];S.final.supports=['none','40051'];
      const C=D.cosmoRaid.search;C.minFront=0;C.minDealer=0;C.screen.runs=2;C.rerank.runs=2;C.final.runs=2;
      C.poolSize=12;C.maxPool=12;C.rerank.keep=18;
      $('assume-growth').checked=true;condChanged();
    }''')
    # Synthetic loader/worker contract: all fixture bosses are supported. Live sim=false remains covered by cosmo_search/auto_level.
    page.evaluate("D.cosmoRaid.bosses.forEach(b=>b.sim=true)")
    for kind, state, selector in [('guild', 'GSR', '#guild-search [data-gs="start"]'), ('cosmo', 'CSR', '#cosmo-search [data-cs="start"]')]:
        page.select_option('#content', value=page.evaluate(f"String(contents.findIndex(c=>c.key==='{kind}'))"))
        settle(page)
        page.evaluate("GS.sel={level:0,tiers:[0,0,0,0]};CSR.optLevel=0;renderGuild();renderCosmoSearch()")
        page.click(selector)
        page.wait_for_function("GROW.phase==='done'||GROW.phase==='error'", timeout=180000)
        assert page.evaluate('GROW.phase') == 'done', page.evaluate('GROW.errors')
        assert page.evaluate(f"{state}.phase==='done' && {state}.rows.length>0")
        assert page.locator(f'[data-k="growth-{kind}-card"]').count() == 1
        assert_growth_no_slot_plan(page)
        assert page.evaluate('growthBetter(GROW.result.kind,GROW.result.baseline,GROW.result.best)')
        assert page.evaluate('JSON.stringify(MI.info)===stage23Original')
        page.click('#result-tab-growth')
        assert '키워야 함' in page.inner_text('#growth-result')
        field = 'sum' if kind == 'cosmo' else 'score'
        shown = page.locator('#growth-result [data-k="growth-season-score"]')
        assert shown.is_visible()
        assert shown.locator('b').inner_text() == page.evaluate(f'Ux.num(GROW.result.best.{field})')
        def seasonal_tab_layout():
            assert page.evaluate(f"$('{kind}-search').nextElementSibling===$('growth-result')")
            gap=page.evaluate("$('growth-result').getBoundingClientRect().top-$('result-tabs').getBoundingClientRect().bottom")
            assert 0<=gap<=24,gap
        seasonal_tab_layout()
        page.evaluate("$('out').append($('growth-result'))")
        try:
            seasonal_tab_layout()
        except AssertionError:
            pass
        else:
            raise AssertionError('seasonal tab separation mutation survived')
        finally:
            page.evaluate('growthPaint()')
        seasonal_tab_layout()
        assert page.evaluate("document.querySelector('#growth-result .season-chips').getBoundingClientRect().top < document.querySelector('#growth-result .rowcards').getBoundingClientRect().top")
        assert '깰 수 있음' not in page.inner_text('#growth-result [data-k="growth-summary"]'), '점수 개선을 클리어 보장으로 쓰지 않음'
        page.screenshot(path=os.path.join(ctx.shots,f'ui3_{kind}_growth.png'),full_page=True)
        if kind=='guild':
            page.evaluate('window.ui3Req=REQ;REQ=true;slotPaint()')
            def slot_location():
                assert page.evaluate("$('out').contains($('star-link-result'))")
            slot_location()
            page.evaluate("$('growth-result').after($('star-link-result'))")
            try:
                slot_location()
            except AssertionError:
                pass
            else:
                raise AssertionError('detached slot panel mutation survived')
            finally:
                page.evaluate('slotPaint();REQ=ui3Req')
            page.click('#tab-info')
            assert page.locator('#star-link-result').is_hidden()
            assert page.locator('#growth-result').is_hidden()
            page.click('#tab-reco')
            assert page.locator('#growth-result').is_visible()
        else:
            assert page.locator('#star-link-result').count()==0, '코스모 전환 뒤 길방 슬롯 패널이 남지 않음'
        assert page.evaluate('GROW.result.snapshot.errors.length') == 0
        if kind == 'cosmo':
            assert page.evaluate('new Set(GROW.result.best.teams.flatMap(t=>t.keys)).size') == 12
            assert page.locator('#growth-result .gc').count() == 12
            assert page.evaluate('stage23SpeedWrites.length>0 && stage23SpeedWrites.every(x=>!x.grown)')
        else:
            assert page.evaluate('GROW.result.best.prog>0')
            assert page.locator('#growth-result .gc').count() == 4
            assert page.locator('#growth-result [data-growth-field="level"]').count() == 4
        original = page.evaluate(f'JSON.stringify({state}.rows)')
        field = 'sum' if kind == 'cosmo' else 'score'
        page.evaluate(f'window.savedMetric=GROW.result.best.{field};GROW.result.best.{field}=GROW.result.baseline.{field};growthPaint()')
        assert page.get_attribute('#growth-result', 'data-state') == 'none' and '점수가 높은 편성은 찾지 못했음' in page.inner_text('#growth-result [data-k="growth-none"]')
        assert page.locator('#growth-result .gc').count() == 0
        page.evaluate(f'GROW.result.best.{field}=savedMetric;growthPaint()')
        assert page.evaluate(f'JSON.stringify({state}.rows)') == original
        page.set_viewport_size({'width': 390, 'height': 844})
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
        if kind == 'cosmo':
            page.click('#tab-info')
            page.wait_for_selector('#growth-priority [data-k="growth-rank-row"]')
            assert page.locator('#growth-priority > [data-k="growth-rank-row"]').count() == 5
            assert page.locator('#growth-priority details [data-k="growth-rank-row"]').count() == 7
            assert '2개 콘텐츠' in page.inner_text('#growth-priority')
            assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
            page.click('#tab-reco')
    # Keep a real seasonal search pending in its copied state, then cross the end boundary.
    # Worker replies are held; production cancellation must terminate them and prevent a late card.
    for kind in ['guild', 'cosmo']:
        page.evaluate('''() => {
          growthCancel();$('assume-growth').checked=false;window.stage23Hold=true;
        }''')
        page.select_option('#content', value=page.evaluate(f"String(contents.findIndex(c=>c.key==='{kind}'))"))
        settle(page)
        # Closing either season invalidates both owned search states; prepare the next one again.
        page.evaluate(f"async()=>{{stage23Hold=false;await {kind}SearchStart();stage23Hold=true;}}")
        assert page.evaluate("growthSeasonReady(contents[$('content').value])"), kind
        page.evaluate("$('assume-growth').checked=true;void growthStart(contents[$('content').value],cur[$('stage').value])")
        page.wait_for_function("GROW.phase==='running' && stage23Active>0 && typeof GROW.stop==='function'")
        saved_history = page.evaluate("JSON.stringify(LS.get('growth.history'))")
        page.clock.set_system_time(_dt.datetime.fromisoformat(page.evaluate(f"seasonData('{kind}').end").replace('Z', '+00:00')))
        page.evaluate('seasonRefresh()')
        assert page.evaluate("GROW.phase==='idle' && GROW.stop===null && SIMQ.busy===null && stage23Active===0")
        page.wait_for_timeout(100)
        assert page.locator('#growth-result').count() == 0
        assert page.locator('#star-link-result').count() == 0
        assert page.evaluate("JSON.stringify(LS.get('growth.history'))") == saved_history
        if kind == 'guild':
            assert page.evaluate("!$('growth-priority').hidden")
            assert '1개 콘텐츠' in page.inner_text('#growth-priority')
            assert '2개 콘텐츠' not in page.inner_text('#growth-priority')
        else:
            assert page.evaluate("$('growth-priority').hidden")
    assert page.evaluate('stage23Peak<=Math.max(csWorkers(),8)')
    assert page.evaluate('stage23Requests.every(r=>r.teams.every(t=>t.party.units.every(u=>u.stats_final)))')
    assert not ctx.errors, ctx.errors
    return True, '길방·코스모 같은 탐색 · 종료 시 작업자 취소·순위 제외·기록 보존'


def test_season_gate(browser, ctx):
    """One page: closed/current/future/unknown seasons, direct calls and hidden bypass."""
    page = open_page(browser, ctx, query='?auto=0', info=SYNTH, wait=False, raid_ui=True, season_bypass=False,
                     setup=lambda pg: pg.clock.install(time=_dt.datetime(2026, 11, 6, 12, tzinfo=_dt.timezone(_dt.timedelta(hours=9)))))
    wait_myinfo(page)
    page.evaluate('''() => {
      window.gateLoads=0;window.originalMiGrowth=miGrowth;
      miGrowth=async()=>{gateLoads++;throw Error('synthetic gate entry reached');};
      window.gatePeriod={start:'2026-11-01T04:00:00+09:00',end:'2026-11-05T04:00:00+09:00'};
      Object.assign(D.guild.season,gatePeriod);D.cosmoRaid.seasonPeriod={...gatePeriod};
    }''')
    # Synthetic loader/worker contract: all fixture bosses are supported. Live sim=false remains covered by cosmo_search/auto_level.
    page.evaluate("D.cosmoRaid.bosses.forEach(b=>b.sim=true)")
    for key, selector, state in [('guild', '#guild-search [data-gs="start"]', 'GSR'), ('cosmo', '#cosmo-search [data-cs="start"]', 'CSR')]:
        page.select_option('#content', value=page.evaluate(f"String(contents.findIndex(c=>c.key==='{key}'))"))
        settle(page)
        page.evaluate('seasonRefresh()')
        assert page.inner_text('#season-chip') == '미오픈'
        assert '[미오픈]' in page.locator('#content option:checked').inner_text()
        assert '2026-11-05' in page.get_attribute('#season-chip', 'title')
        assert '시즌 종료 — 새 시즌 자료 반영 전' in page.inner_text('#season-note')
        assert page.locator(selector).is_disabled()
        page.evaluate(f'''async()=>{{
          $('assume-growth').checked=true;
          await {key if key == 'guild' else 'cosmo'}SearchStart();
          await growthStart(contents[$('content').value],cur[$('stage').value]);showReco();runCore();
        }}''')
        assert page.evaluate('gateLoads') == 0
        assert page.evaluate("SIMQ.busy===null && GROW.phase!=='running'")
        page.evaluate("history.replaceState(null,'','?auto=0&dev=1');seasonRefresh()")
        assert page.locator(selector).is_enabled()
        page.click(selector)
        page.wait_for_function('gateLoads===1')
        assert page.evaluate(f'{state}.msg') == 'synthetic gate entry reached'
        page.evaluate("history.replaceState(null,'','?auto=0');gateLoads=0;seasonRefresh()")
        assert page.locator(selector).is_disabled()
    # Unknown dates stay available and visibly labelled; a future season is closed.
    page.evaluate('D.cosmoRaid.seasonPeriod={};seasonRefresh()')
    assert page.inner_text('#season-chip') == '기간 미확인'
    assert page.locator('#cosmo-search [data-cs="start"]').is_enabled()
    page.evaluate("D.cosmoRaid.seasonPeriod={start:'2026-12-01T04:00:00+09:00',end:'2026-12-05T04:00:00+09:00'};seasonRefresh()")
    assert page.inner_text('#season-chip') == '미오픈'
    assert page.inner_text('#season-note') == '시즌 시작 전'
    assert page.locator('#cosmo-search [data-cs="start"]').is_disabled()
    # The open page must disable itself at the exact end, without reload.
    page.evaluate("D.cosmoRaid.seasonPeriod={start:new Date(Date.now()-1000).toISOString(),end:new Date(Date.now()+1000).toISOString()};seasonRefresh()")
    assert page.locator('#cosmo-search [data-cs="start"]').is_enabled()
    page.clock.fast_forward(2000)
    assert page.locator('#cosmo-search [data-cs="start"]').is_disabled()
    page.set_viewport_size({'width':390,'height':844})
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
    page.screenshot(path=os.path.join(ctx.shots, 'season_gate_mobile.png'), full_page=True)
    assert not ctx.errors, ctx.errors
    page.close()
    return True, '미오픈 칩·탐색/육성 차단·dev 우회·기간 미확인·시작 전·종료 경계·390px'


def test_patch1126_direct(browser, ctx):
    """Real direct editor/worker: released guild and equipment, storage, links and stale results."""
    from urllib.parse import urlsplit
    page = open_page(browser, ctx, query='?pm=direct&auto=0', info=None, wait=False,
        setup=lambda pg: pg.add_init_script("localStorage.setItem('pn.guild.v2',JSON.stringify({level:1,support:'fire'}))"))
    page.wait_for_function('DIRECT.slots && DIRECT.mode==="direct"')
    page.evaluate("""() => {
      SIMQ.n=2;
      for(const [slot,key] of ['gwen','fei','professor-m','amora'].entries())directChange({type:'put',slot,key});
    }""")
    def run(page=page):
        page.click('#direct-run')
        page.wait_for_function('!DIRECT.active && DIRECT.rows.now?.status==="done" && DIRECT.rows.now.sig===DIRECT.expected.now?.sig', timeout=240000)
        result = page.evaluate('DIRECT.rows.now.result')
        assert result['n'] == 2
        assert '%' in page.locator('#direct-result-summary').inner_text()
        assert not page.evaluate('DIRECT.runError')
        return result

    names = page.locator('#content option').all_text_contents()
    page.select_option('#content', label=next(n for n in names if n.startswith('길드방어전')))
    page.wait_for_function('directContext().content==="guild" && !document.querySelector("#guild-extra").hidden')
    assert page.evaluate('parseInt(cur[$("stage").value].name)===D.guild.defaultStep')
    assert page.evaluate('simOpt("guild").guild.level===D.guild.challenge.levels.length')
    support = page.evaluate('String(D.guild.supports[0].id)')
    open_fold(page, 'gd-effects')
    page.select_option('#direct-guild-controls [data-g="level"]', '3')
    page.select_option('#direct-guild-controls [data-g="support"]', support)
    first = run()
    assert page.evaluate('DIRECT.rows.now.snapshot.options.guild.seasonId === D.guild.season.id')
    assert len(first['guild']['base_scores']) == 2
    assert page.locator('[data-direct-guild-score]').count() == 1
    assert page.evaluate('DIRECT.rows.now.snapshot.options.guild.level===3')
    share = page.evaluate('shareUrl()')
    snap = page.evaluate('DIRECT.rows.now.snapshot.options.guild')
    saved = page.evaluate('LS.get(guildStoreKey())')
    assert saved['support'] == support and saved['level'] == 3
    # A fresh browser context receives the selected options and party, with no local account.
    target = open_page(browser, ctx, query='?' + urlsplit(share).query+'&auto=0', info=None, wait=False)
    target.wait_for_function('DIRECT.slots && DIRECT.mode==="direct"')
    assert target.evaluate('simOpt("guild").guild') == snap
    assert target.evaluate('DIRECT.draft.slots.every(Boolean)')
    target.close()
    stages = page.eval_on_selector('#stage', 's=>[...s.options].map(o=>({value:o.value,text:o.textContent}))')
    assert len(stages) == page.evaluate('D.guild.steps.length')
    positive = False
    for option in reversed(stages):
        page.select_option('#stage', option['value'])
        opts = page.evaluate('simOpt("guild").guild')
        assert opts['support'] == support
        if opts['step'] != page.evaluate('D.guild.defaultStep'):
            assert opts['level'] == 0 and opts['sets'] == [0,0,0,0]
        result = run()
        positive |= result['prog'] > 0
    assert positive
    old = open_page(browser, ctx, query='?pm=direct&c=guild&gs=30111&auto=0', info=None, wait=False)
    old.wait_for_function('DIRECT.slots')
    old.evaluate('d=>{DIRECT.draft=d;directPaint()}',page.evaluate('DIRECT.draft'))
    assert old.evaluate('SHARE.guildExpired && seasonBlocked("guild")')
    assert old.locator('#direct-run').is_disabled()
    old.close()
    # Each equipment tab exposes both new stages through the ordinary filters.
    # Standard level 200 dies before damaging these level 3549/3777 enemies.
    # Use a deliberately strong synthetic account so a disabled battle path fails.
    strong = load_json(FULL)
    strong['star_link_level'] = 4000
    strong['star_link']['level'] = 4000
    for unit in strong['units']:
        unit['level'] = 4000
    assert page.evaluate('(info)=>miApply(info)', strong)
    wait_myinfo(page)
    idx = page.evaluate('contents.findIndex(c=>c.key==="equip")')
    page.select_option('#content', str(idx))
    targets = page.evaluate('contents[$("content").value].stages.filter(s=>/ (XXI|XXII)$/.test(s.name.normalize("NFKC"))).map(s=>({tab:s.tab,name:s.name}))')
    assert len(targets) == 6, targets
    for stage in targets:
        page.fill('#q', stage['name'])
        page.select_option('#stage', index=0)
        assert page.evaluate('cur[$("stage").value].name') == stage['name']
        result = run()
        assert result['prog'] > 0, stage
        link = page.evaluate('shareUrl()')
        target = open_page(browser, ctx, query='?' + urlsplit(link).query+'&auto=0', info=None, wait=False)
        target.wait_for_function('DIRECT.slots')
        assert target.evaluate('cur[$("stage").value].name') == stage['name']
        assert target.evaluate('DIRECT.draft.slots.every(Boolean)')
        target.close()
    # Synthetic myinfo uses the same new stages, exact owned stats, and grown snapshots.
    from test_direct_party import pick_four
    groups = list(load_json(os.path.join(ROOT, 'data/growth.json'))['tactics'])
    def complete_tactics(pg):
        pg.add_init_script('''(() => {const i=JSON.parse(localStorage.getItem('pn.myinfo'));
          for(const k of %s)i.tactics.groups[k]={level:0,attack:0,defense:0,hp:0};
          localStorage.setItem('pn.myinfo',JSON.stringify(i));})()''' % json.dumps(groups))
    target = open_page(browser,ctx,query='?pm=direct&c=equip&auto=0',info=SYNTH,wait=False,setup=complete_tactics)
    wait_myinfo(target)
    target.wait_for_function('DIRECT.slots && DIRECT.values')
    pick_four(target)
    target.fill('#q',targets[0]['name'])
    target.select_option('#stage',index=0)
    target.evaluate("SIMQ.n=2;directChange({type:'grown',slot:0,value:true})")
    run(target)
    assert target.evaluate('DIRECT.rows.now.snapshot.party.units.every(u=>u.stats_override) && !!DIRECT.expected.grown')
    target.close()
    assert not ctx.errors, ctx.errors
    page.close()
    return True, '직접 편성: 길드 전 단계·지원·도전·실제 시뮬·만료·저장·공유, 장비 6단계 실제 시뮬·공유'


TESTS = [test_patch1126_direct, test_season_gate, test_growth_controls, test_growth_stage23, test_star_link_slots, test_assumed_growth, test_assumed_legacy, test_assumed_corridor, test_load_no_errors, test_quick_default, test_quick_owned_small, test_browser_sim,
         test_browser_sim_blocked, test_sim_auto_and_override, test_manual_mode, test_cosmo_joint, test_rekindle_ui, test_mobile_layout, test_python_js_topk_parity]
TESTS.append(test_cosmo_auto_level)
TESTS.append(test_guild_search)
TESTS.append(test_request_diagnostics)
TESTS.append(test_sim_timeout_partial)
TESTS.append(test_screen_stop_notice)
TESTS.append(test_screen_bundle_controls)
TESTS.append(test_guild_search_dropped)
TESTS.append(test_guild_season_rollover)
TESTS.append(test_break_skill_select)
TESTS.append(test_break_skill_compare)
TESTS.append(test_break_compare_cancel_after_team_change)
TESTS.append(test_gimmick_slot_owned)
TESTS.append(test_gimmick_avoid)
TESTS.append(test_boss_gimmick_mobile)
TESTS.extend([test_myinfo_required, test_myinfo_import_clear, test_myinfo_use_toggle, test_myinfo_rules_mobile, test_myinfo_sim])
TESTS.extend([test_share_link, test_sim_runs, test_press_to_compute])
TESTS.extend([test_skill_view, test_skill_retry])
def test_myinfo_level_compat(browser, ctx):
    """Legacy warning, source boundary, and unknown-slot warning in the real UI."""
    ctx.errors.clear()
    page = open_page(browser, ctx, info=os.path.join(FIXTURES, 'myinfo_legacy.json'))
    choose(page, '작전 (일반)', 'SECTOR 1-3')
    page.click('#tab-info')
    assert '구원자별 레벨 없음 · 다시 불러오기 권장' in page.locator('#mi-meta').text_content()
    assert page.locator('#mi-meta .reload-needed').count() == 1
    assert all(t == 'Lv120' for t in page.locator('#mi-list .mi-level').all_text_contents())
    updated = json.loads(open(SYNTH, encoding='utf-8').read())
    updated['star_link_level'] = updated['star_link']['level'] = 201
    updated['star_link']['slots'].append(dict(index=99, id=900099))
    page.evaluate('(info) => miApply(info)', updated)
    page.wait_for_function('() => !MI.pending && !!MI.growth')
    assert '구원자별 레벨 없음' not in page.locator('#mi-meta').text_content()
    assert '스타링크 슬롯 구원자 정보 없음' in page.locator('#mi-meta').text_content()
    assert page.locator('#mi-list [data-uid="1001"] .mi-level').inner_text() == 'Lv201'
    assert page.locator('#mi-list [data-uid="1001"] .mi-link').inner_text() == '스타링크 · 소스'
    page.click('#mi-list button[data-mi-sheet="1001"]')
    page.wait_for_selector('#mi-dlg .mi-level')
    assert page.locator('#mi-dlg .mi-level').inner_text() == 'Lv201'
    assert page.locator('#mi-dlg .mi-link').inner_text() == '스타링크 · 소스'
    assert not ctx.errors, ctx.errors
    page.close()
    return True, '옛 형식 경고·201 소스·슬롯 경고·상세 실효 레벨'


TESTS.extend([test_myinfo_full, test_myinfo_level_compat])
TESTS.append(test_graph_evidence)
TESTS.append(test_stage_search)
TESTS.append(test_equip_goal_option)
TESTS.append(test_guild_defense)
TESTS.append(test_cosmo_search)
TESTS.append(test_cosmo_retry)


def test_patch1112_cards(browser, ctx):
    """계산 없이 신규 두 카드·이미지·스킬 연결과 아세라 UID 분리를 확인한다."""
    page = open_page(browser, ctx, query='?auto=0', info=None, wait=False)
    for key,uid,name in [('gille',1020,'길레'),('asherah-order-striker',1061,'아세라')]:
        tile = page.locator('#own .tile').filter(has=page.locator('input[data-k="'+key+'"]'))
        assert tile.count() == 1
        assert name in tile.inner_text()
        assert page.evaluate('(key) => BYKEY[key].uid',key) == uid
        assert page.evaluate('(key) => BYKEY[key].kind',key) == 'C'
        # 실제 카드 렌더러(추천/스킬 보기에서 사용하는 이미지)를 확인한다.
        page.evaluate('(key) => { const d=document.createElement("div"); d.id="patch-card-"+key; d.innerHTML=tile(BYKEY[key]); document.body.append(d); }',key)
        page.wait_for_function('(key) => {const imgs=[...document.querySelectorAll("#patch-card-"+key+" img")]; return imgs.length>0&&imgs.every(i=>i.complete&&i.naturalWidth>0)}',arg=key)
        assert page.evaluate('async(uid) => (await (await fetch("data/savior_skills.json")).json())[uid].length',str(uid)) > 0
    assert page.evaluate('() => new Set(R.filter(s=>s.name==="아세라").map(s=>s.uid)).size') == 3
    page.screenshot(path=os.path.join(ctx.shots,'patch1112_cards.png'))
    assert not ctx.errors, ctx.errors
    page.close()
    return True, '신규 두 카드·이미지·코즈믹 분류·UID 분리'


TESTS.append(test_patch1112_cards)


def test_shifter_tags(browser, ctx):
    """실제 카드·내 정보·상세의 복수 태그와 같은 이름의 일반판 분리를 확인함."""
    page = open_page(browser, ctx, query='?auto=0', info=SYNTH, wait=False)
    wait_myinfo(page)
    key = 'asherah-order-striker'
    own = page.locator('#own .tile').filter(has=page.locator(f'input[data-k="{key}"]'))
    assert own.locator('.kind > span').all_text_contents() == ['COSMIC', 'SHIFTER']
    assert page.evaluate('(key) => BYKEY[key].kinds', key) == ['C', 'S']
    assert page.evaluate('R.filter(s=>s.name==="아세라"&&s.uid!==1061).every(s=>!s.kinds?.includes("S"))')
    # 추천 카드에서 쓰는 실제 렌더 함수. 가상 계정에 신규 구원자 한 명만 추가함.
    page.evaluate('''async key => {
      const node=document.createElement('div');node.id='shifter-card';
      node.style.width='260px';node.innerHTML=tile(BYKEY[key]);document.body.append(node);
      const info=structuredClone(MI.info),unit=structuredClone(info.units[0]);
      unit.id=1061;info.units.push(unit);await miApply(info);
    }''', key)
    card = page.locator('#shifter-card')
    assert card.locator('.kind > span').all_text_contents() == ['COSMIC', 'SHIFTER']
    assert card.locator('.k-S').evaluate('(el)=>getComputedStyle(el).color') == 'rgb(139, 220, 255)'
    page.click('#tab-info')
    page.fill('#mi-q', '아세라')
    row = page.locator('#mi-list [data-uid="1061"]')
    assert row.locator('.kind > span').all_text_contents() == ['COSMIC', 'SHIFTER']
    assert page.locator('#mi-list [data-uid="1001"] .k-S').count() == 0
    row.locator('[data-mi-sheet]').click()
    page.wait_for_selector('#mi-dlg .k-S')
    assert page.locator('#mi-dlg .kind > span').all_text_contents() == ['COSMIC', 'SHIFTER']
    cosmic, shifter = [page.locator('#mi-dlg '+c).bounding_box() for c in ('.k-C', '.k-S')]
    assert abs(cosmic['y'] - shifter['y']) < 5
    assert shifter['x'] >= cosmic['x'] + cosmic['width']
    page.wait_for_function('''() => [...document.querySelectorAll('#mi-dlg .ms-art img')]
        .every(i=>i.complete&&i.naturalWidth>0)''')
    page.screenshot(path=os.path.join(ctx.shots, 'shifter.png'))
    page.set_viewport_size({'width': 390, 'height': 844})
    assert page.locator('#mi-dlg .k-S').is_visible()
    assert not ctx.errors, ctx.errors
    page.close()
    return True, '카드·내 정보·상세 COSMIC+SHIFTER·하늘색 칩·일반판 분리'


TESTS.append(test_shifter_tags)


def test_clash(browser, ctx):
    """격전 의뢰 목록 → 실제 Pyodide 결과 카드 → 종료 시 미오픈. 가상 계정 사용."""
    page = open_page(browser, ctx, info=SYNTH, season_bypass=False,
                     setup=lambda pg: pg.clock.install(time=_dt.datetime(2026, 11, 13, 12,
                         tzinfo=_dt.timezone(_dt.timedelta(hours=9)))))
    choose(page, '격전 의뢰', '폐쇄된 심상')
    assert page.locator('#content option:checked').inner_text() == '격전 의뢰'
    # 격전 의뢰는 스테이지 18개(검색창 숨김 기준 20개 이하) → 검색 대신 목록에서 고름
    assert page.evaluate("cur.length") == 18 and '폐쇄된 심상' in page.evaluate("cur[$('stage').value].tabLabel+' '+(cur[$('stage').value].label||cur[$('stage').value].name)")
    assert page.evaluate("D.contents.find(c=>c.key==='clash').stages.length") == 18
    assert page.evaluate("MyInfoStats.rule_for_content('clash')") == 'normal'
    assert page.locator('.party[data-party="1"] button[data-sim="1"]').count(), page.inner_text('#out')
    page.click('.party[data-party="1"] button[data-sim="1"]')
    wait_sim_done(page)
    assert page.locator('.party[data-party="1"] .mi-verdict').count() == 1
    assert page.locator('.party[data-party="1"] [data-k="simstate"]').get_attribute('data-state') == 'done'
    assert page.evaluate("PN_SIMQ.lastReq.req.stage").startswith('clash/')
    page.screenshot(path=os.path.join(ctx.shots, 'clash.png'), full_page=True)
    page.clock.set_system_time(_dt.datetime(2026, 12, 3, 4, tzinfo=_dt.timezone(_dt.timedelta(hours=9))))
    page.evaluate('seasonRefresh()')
    assert page.inner_text('#season-chip') == '미오픈'
    assert '[미오픈]' in page.locator('#content option:checked').inner_text()
    assert page.evaluate("seasonBlocked('clash')")
    assert not ctx.errors, ctx.errors
    page.close()
    return True, '격전 의뢰 3탭×6단계·정상 레벨·실제 시뮬 결과·기간 종료 미오픈'


TESTS.append(test_clash)


def test_potential_unsupported(browser, ctx):
    """Real worker retains a known potential name when its effect cannot be parsed."""
    ctx.errors.clear()
    # 11026 is supported now. Inject a parser gap in the served fixture only,
    # matching potential_coverage_test.py; production data and engine stay intact.
    combat = load_json(os.path.join(ROOT, 'data', 'myinfo_combat.json'))
    combat['potentials']['25004']['1']['effects'] = ['[알 수 없는 시점] 자신에게 알 수 없는 효과']
    def setup(page):
        page.context.route('**/data/myinfo_combat.json*', lambda route: route.fulfill(
            status=200, content_type='application/json', body=json.dumps(combat, ensure_ascii=False)))
    page = open_page(browser, ctx, info=SYNTH, setup=setup)
    info = json.loads(open(SYNTH, encoding='utf8').read())
    for u in info['units']:
        u['gauntlet']['potentials'] = [[25004, 1, 0, 0]]
    page.evaluate('(info) => miApply(info)', info)
    page.wait_for_function('() => !!MI.growth && !MI.pending')
    choose(page, '작전 (일반)', 'SECTOR 1-3')
    page.evaluate('() => {SIMQ.n=1;run()}')
    page.click('.party[data-party="1"] button[data-sim="1"]')
    wait_sim_done(page)
    warning = page.locator('[data-k="potential-unsupported"]').first
    assert '지원하지 않음' in warning.inner_text()
    assert warning.is_visible()
    assert warning.locator('details, [data-help]').count() == 0
    assert '끝없는 종착점' in warning.inner_text()
    assert page.evaluate('() => Object.values(SIMQ.res).some(r=>r.unsupported?.some(x=>x.raw.includes("끝없는 종착점")))')
    page.screenshot(path=os.path.join(ctx.shots, 'potential_unsupported.png'))
    assert not ctx.errors, ctx.errors
    page.close()
    return True, '실제 작업자 → 웹 요약 → 결과 카드에 미지원 잠재력 이름 표시'


TESTS.append(test_potential_unsupported)


def test_ux_step12(browser, ctx):
    """Actual synthetic searches + 390px touch, help/menu interactions, exported UI shots."""
    page = open_page(browser, ctx, '?auto=0', info=None, wait=False, has_touch=True)
    page.wait_for_function('window._ready')

    def caught_mutation(change, audit, restore):
        page.evaluate(change)
        try:
            audit()
        except AssertionError:
            pass
        else:
            raise AssertionError('UI review mutation survived: ' + change)
        finally:
            page.evaluate(restore)
        audit()

    def selection_audit():
        assert page.locator('.input-panel').is_visible()
        assert page.locator('#content').is_visible() and page.locator('#stage').is_visible()

    def card_audit():
        assert page.evaluate('''() => {
          const cards=[...document.querySelectorAll('.party[data-party="1"] .rowcards .gc')];
          const st=cur[$('stage').value],key=document.querySelector('.party[data-party="1"]').dataset.team;
          const t=LASTQ[1].rows.find(t=>t.keys.slice().sort().join(',')===key),r=SIMQ.res[simSig(st,t)];
          return cards.length===4&&!!r?.u&&cards.every(c=>{
            const s=BYKEY[c.dataset.key],sub=c.querySelector('.csb'),chip=c.querySelector('.simu'),meta=c.querySelector('.mi-chips');
            const [sh,dp]=r.u[s.key],expected=`피해 ${Math.round(sh*100)}% · 탈락 ${Math.round(dp*100)}%`;
            if(!sub||sub.textContent!==s.sub||!sub.checkVisibility()||!chip||!chip.checkVisibility()||chip.textContent!==expected)return false;
            const box=chip.getBoundingClientRect(),style=getComputedStyle(chip);
            return c.querySelector('.cnm').nextElementSibling===sub&&(!meta||meta.getBoundingClientRect().bottom<=box.top)
              &&chip.scrollWidth<=chip.clientWidth&&box.left>=c.getBoundingClientRect().left&&box.right<=c.getBoundingClientRect().right
              &&box.height<=parseFloat(style.lineHeight)+parseFloat(style.paddingTop)+parseFloat(style.paddingBottom)+2.1;
          });
        }'''), f'visible per-unit damage/death values, subtitle, metadata order and single-line chips at {page.evaluate("innerWidth")}px'

    def compact_layout(state):
        assert page.evaluate('''() => [...document.querySelectorAll(innerWidth<=600?'.gc .mi-member-star':'#growth-result .mi-member-star')].every(e=>
          ['none','normal','""'].includes(getComputedStyle(e,'::before').content))'''), 'no separator at the beginning of a metadata line'
        alternatives = page.locator('.party[data-party="1"] .alternatives')
        if alternatives.count() and alternatives.is_visible():
            total = alternatives.locator('.qrow').count()
            assert alternatives.locator('.qrow:visible').count() == min(2, total)
            fold = alternatives.locator('.alternatives-more')
            assert fold.count() == int(total > 2)
            if total > 2:
                assert fold.locator('summary').inner_text() == f'더 보기(+{total-2})'
                fold.locator('summary').tap()
                assert alternatives.locator('.qrow:visible').count() == total
                assert fold.locator('summary').inner_text() == '접기'
                fold.locator('summary').tap()
        if state not in ('growth', 'tabs_growth'):
            return
        assert page.locator('#growth-result [data-growth-field]').count() == 24
        assert page.locator('#growth-result [data-power-delta="0"]').count() == 0
        assert '+0' not in page.inner_text('[data-k="growth-components"]')
        assert '공명' not in page.inner_text('[data-k="growth-components"]')
        assert page.evaluate('''() => [...document.querySelectorAll('#growth-result .growth-task-row')].every(row=>{
          const chips=[...row.querySelectorAll('.growth-todo')];
          const boxes=chips.map(e=>e.getBoundingClientRect());
          return chips.length===6&&chips.every(e=>e.scrollWidth<=e.clientWidth)&&boxes.every((a,i)=>
            boxes.slice(i+1).every(b=>a.right<=b.left+1||b.right<=a.left+1||a.bottom<=b.top+1||b.bottom<=a.top+1));
        })'''), 'all changed values must fit without clipping or overlapping'

    def shot(state):
        for suffix, width, height in [('d', 1280, 900), ('m', 390, 844)]:
            page.set_viewport_size({'width': width, 'height': height})
            page.evaluate('window.scrollTo(0,0)')
            page.evaluate("document.querySelectorAll('img[loading=lazy]').forEach(i=>i.loading='eager')")
            page.wait_for_function("[...document.images].filter(i=>i.getBoundingClientRect().width).every(i=>i.complete)")
            # 그웬 그림은 화면(뷰포트)에 들어와야 주소를 받음(ux_ui.js IntersectionObserver). 안내가 길어져(9f2a218 6단계)
            # 첫 화면 아래로 밀린 그림이 있으므로, 보이는 그웬 그림마다 화면 안으로 스크롤해 실제로 받아질 때까지 기다림.
            page.evaluate('''async () => {
              for(const i of document.querySelectorAll('img[data-gwen-art]')){
                if(!i.getBoundingClientRect().width||!i.checkVisibility({visibilityProperty:true}))continue;
                i.scrollIntoView({block:'center'});
                for(let t=0;t<200&&!(i.hasAttribute('src')&&i.complete&&i.naturalWidth>0);t++)await new Promise(r=>setTimeout(r,25));
              }
              scrollTo(0,0);
            }''')
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), state
            # 그웬 그림은 실제로 보일 때까지 주소(src)를 받지 않는다(닫힌 서랍·숨긴 탭). 주소가 있거나 보이는 그림만 깨졌는지 본다
            # 위 스크롤의 IntersectionObserver가 정지/움직임 그림을 교체한 뒤의 로딩도 기다린다.
            # 그웬 그림은 뷰포트에 들어와야 주소를 받는 지연 로딩(ux_ui.js IntersectionObserver)이라, 화면 밖이면서 아직 주소가 없는 것은 정상.
            # 부하 때 위 스크롤 뒤 안내 칸이 다시 그려지면 첫 화면 아래 그림이 새 요소(주소 없음)로 남았음 — 11/28 진단으로 확인(welcome, top 1004px)
            broken = "[...document.images].filter(i=>{const r=i.getBoundingClientRect();if(!r.width)return false;if(i.hasAttribute('src'))return true;if(i.dataset.gwenArt&&(r.bottom<=0||r.top>=innerHeight))return false;return i.checkVisibility({visibilityProperty:true})}).filter(i=>!(i.complete&&i.naturalWidth>0))"
            try:
                page.wait_for_function(f"{broken}.length===0", timeout=15000)
            except Exception:
                # 간헐 실패(전체 실행 부하 때만) 원인 추적용: 어떤 그림이 왜 안 받아졌는지 남김
                bad = page.evaluate(f'''() => {broken}.map(i=>{{const r=i.getBoundingClientRect();return {{src:i.getAttribute('src'),art:i.dataset.gwenArt||null,
                  cls:i.className,complete:i.complete,nw:i.naturalWidth,top:Math.round(r.top),w:Math.round(r.width),inView:r.bottom>0&&r.top<innerHeight}}}})''')
                raise AssertionError(f'{state} {suffix}: 그림 로딩 안 됨 {bad}')
            compact_layout(state)
            if state == 'result':
                card_audit()
            page.evaluate('window.scrollTo(0,0)')
            page.screenshot(path=os.path.join(ctx.shots, f'ui_{state}_{suffix}.png'), full_page=True)
            if state in ('first', 'result'):
                page.screenshot(path=os.path.join(ctx.shots, f'ui_fix2_{state}_{suffix}.png'), full_page=True)

    assert not page.locator('#assume-growth').is_checked()
    selection_audit()
    shot('first')
    # Both render paths used to hide selection when no account was loaded.
    caught_mutation('window.fixRenderChip=renderChip;renderChip=()=>{fixRenderChip();document.querySelector(".input-panel").hidden=!MI.info};renderChip()',
                    selection_audit, 'renderChip=fixRenderChip;renderChip()')
    page.click('#tab-info')
    assert page.locator('.input-panel').is_hidden()
    page.click('#tab-reco')
    selection_audit()
    caught_mutation('window.fixMiTab=miTab;miTab=info=>{fixMiTab(info);document.querySelector(".input-panel").hidden=info||!MI.info};miTab(false)',
                    selection_audit, 'miTab=fixMiTab;miTab(false)')
    # A small public roster exercises the real standard-build worker with no account.
    page.evaluate('EXCL=new Set(R.slice(8).map(s=>s.key))')
    choose(page, '작전 (일반)', 'SECTOR 1-3')
    page.click('[data-go]')
    wait_sim_done(page)
    assert page.evaluate('!MI.info&&!miMode()&&$("grow").value==="1"&&document.querySelectorAll("#own input:checked").length===8')
    assert page.evaluate('Object.values(SIMQ.res).some(r=>r.clear>0)')
    assert '표준 육성 기준' in page.inner_text('.party[data-party="1"] .mi-verdict')
    card_audit()
    # Closed seasons remain reachable using the visible selection controls.
    page.evaluate('''() => {history.replaceState(null,'','?auto=0');window.__legacyRaid=0;
      const period={start:'2000-01-01T00:00:00Z',end:'2000-01-02T00:00:00Z'};
      Object.assign(D.guild.season,period);D.cosmoRaid.seasonPeriod={...period};}''')
    for key in ['guild', 'cosmo']:
        page.select_option('#content', value=page.evaluate(f"String(contents.findIndex(c=>c.key==='{key}'))"))
        settle(page)
        assert page.inner_text('#season-chip') == '미오픈'
        assert '시즌 종료' in page.inner_text('#season-note')
        assert page.locator('#content').is_visible()
        assert page.evaluate('SIMQ.busy===null')
    page.evaluate("history.replaceState(null,'','?auto=0&dev=1');window.__legacyRaid=1;EXCL.clear()")
    choose(page, '작전 (일반)', 'SECTOR 1-3')
    import_synthetic(page)
    wait_myinfo(page)
    # Touch must open help without toggling its adjacent checkbox.
    help_button = page.locator('#growth-hint')
    help_button.tap()
    assert help_button.get_attribute('aria-expanded') == 'true'
    assert not page.locator('#assume-growth').is_checked()
    assert '덜 키운 구원자' in page.inner_text('#ux-popover')
    assert page.locator('#ux-popover').evaluate('(e)=>{const r=e.getBoundingClientRect();return r.left>=0&&r.right<=innerWidth&&r.top>=0&&r.bottom<=innerHeight}')
    help_button.tap()
    assert page.locator('#ux-popover').is_hidden()
    help_button.hover()
    assert page.locator('#ux-popover').is_visible()
    page.keyboard.press('Escape')
    assert page.locator('#ux-popover').is_hidden()
    help_button.tap()
    page.locator('h1').tap()
    assert page.locator('#ux-popover').is_hidden()
    page.click('#optbox > summary')
    assert page.locator('#m-manual, input[name="mode"]').count() == 0 and '수동' not in page.locator('#option-chips').inner_text()
    assert page.locator('#share-link').is_visible()
    page.click('#optbox > summary')
    assert page.locator('#share-link').is_hidden()
    choose(page, '작전 (일반)', 'SECTOR 1-3')
    page.click('[data-go]')
    wait_sim_done(page)
    assert page.locator('.party[data-party="1"] [data-position="front"]').count() == 2
    assert page.locator('.party[data-party="1"] [data-position="back"]').count() == 2
    assert page.locator('.party[data-party="1"] .gc .mi-member-star').count() == 4
    assert page.locator('.party[data-party="1"] .mi-verdict').get_attribute('data-state') == 'done'
    assert page.locator('.party[data-party="1"] [data-verdict]').count() == 1
    assert '권장 전투력' in page.inner_text('.party[data-party="1"] .mi-verdict')
    assert page.locator('.party[data-party="1"] > .qbox > .qrow[data-key]').count() == 0
    shot('result')
    # Stress the widest percentage labels without adding another simulation.
    page.evaluate('''() => {
      const st=cur[$('stage').value],key=document.querySelector('.party[data-party="1"]').dataset.team;
      const t=LASTQ[1].rows.find(t=>t.keys.slice().sort().join(',')===key);
      window.fixMetricsResult=SIMQ.res[simSig(st,t)];window.fixUnitMetrics=fixMetricsResult.u;
      fixMetricsResult.u=Object.fromEntries(Object.keys(fixUnitMetrics).map(k=>[k,[1,1]]));run(true);
    }''')
    for width in [320, 390, 600, 601, 760, 761]:
        page.set_viewport_size({'width': width, 'height': 900})
        card_audit()
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    page.set_viewport_size({'width': 390, 'height': 844})
    caught_mutation('''window.fixLayout=document.createElement('style');fixLayout.textContent='@media(max-width:760px){.rowcards{grid-template-columns:repeat(4,minmax(0,1fr))!important}}';document.head.append(fixLayout)''',
                    card_audit, 'fixLayout.remove()')
    page.evaluate('fixMetricsResult.u=fixUnitMetrics;run(true)')
    caught_mutation("window.fixCard=card;card=(...args)=>fixCard(...args).replace(/<div class=\"simu\">[\\s\\S]*<\\/div><\\/div>$/, '</div>');run(true)",
                    card_audit, 'card=fixCard;run(true)')
    caught_mutation("window.fixCard=card;card=(...args)=>fixCard(...args).replace(/<div class=\"csb\">.*?<\\/div>/, '');run(true)",
                    card_audit, 'card=fixCard;run(true)')
    page.click('#tab-info')
    shot('myinfo')
    page.click('#tab-reco')
    choose(page, '작전 (일반)', 'SECTOR 15-3')
    overwrite_account(page)
    overwrite_audit(page, require_card=True)
    assert page.locator('#growth-result').get_attribute('data-state') == 'done'
    page.click('#result-tab-now')
    result_tabs_audit(page)
    page.evaluate('window.tabsUrl=location.href;window.tabsShare=shareUrl();window.tabsStorage=JSON.stringify(localStorage)')
    assert '클리어 ' in page.inner_text('#result-tab-now')
    assert '맞추면 ' in page.inner_text('#result-tab-growth') and '↑' in page.inner_text('#result-tab-growth')
    assert page.locator('.result-recommend').is_visible() == page.evaluate('GROW.result.baseline.clear<.5')
    shot('tabs_now')
    # Manual keyboard activation: arrows move focus; Enter/Space select the panel.
    page.focus('#result-tab-now')
    page.keyboard.press('ArrowRight')
    assert page.locator('#result-tab-growth').evaluate('(e)=>e===document.activeElement')
    result_tabs_audit(page)
    page.keyboard.press('Enter')
    result_tabs_audit(page, 'growth')
    page.keyboard.press('ArrowLeft')
    page.keyboard.press('Space')
    result_tabs_audit(page)
    page.locator('#result-tab-growth').tap()
    result_tabs_audit(page, 'growth')
    page.evaluate('growthPaint()')
    result_tabs_audit(page, 'growth')
    assert page.evaluate('location.href===tabsUrl&&shareUrl()===tabsShare&&JSON.stringify(localStorage)===tabsStorage'), 'tabs must not alter URL, sharing, or persisted preferences'
    # Mutation: exposing both cards must be caught by the visible-panel audit.
    page.locator('#result-now').evaluate("e=>e.classList.remove('ux-tab-hidden')")
    try:
        result_tabs_audit(page, 'growth')
    except AssertionError:
        pass
    else:
        raise AssertionError('simultaneously visible result mutation survived')
    finally:
        page.evaluate('growthPaint()')
    # Mutation: a controller that defaults to growth must fail the default audit.
    page.evaluate('''() => {growthTabs.reset();window.tabsUpdate=growthTabs.update;
      growthTabs.update=(...args)=>{tabsUpdate(...args);$('result-tab-growth').click();};growthPaint();}''')
    try:
        result_tabs_audit(page)
    except AssertionError:
        pass
    else:
        raise AssertionError('wrong default selection mutation survived')
    finally:
        page.evaluate('growthTabs.update=tabsUpdate;growthTabs.reset();growthPaint()')
    result_tabs_audit(page)
    # Off, tied, and worse results restore the single current-account card.
    page.evaluate("$('assume-growth').checked=false;growthPaint()")
    assert page.locator('#result-tabs, #growth-result').count() == 0
    assert page.locator('#out > [data-party="1"]').is_visible()
    page.evaluate("$('assume-growth').checked=true;growthPaint()")
    result_tabs_audit(page)
    for value in ['GROW.result.baseline.clear', 'Math.max(0,GROW.result.baseline.clear-.1)']:
        page.evaluate('window.tabsBest=GROW.result.best.clear;GROW.result.best.clear='+value+';growthPaint()')
        # 없음이어도 탭은 그대로: 「지금」 탭이 보이고 육성 탭은 안내만 담는다. 「추천」 표시는 없음
        result_tabs_audit(page)
        assert page.locator('#growth-result:not([data-state="none"])').count() == 0
        assert page.locator('#growth-result [data-k="growth-none"]').count() == 1
        assert page.locator('#out > [data-party="1"]').is_visible() and page.locator('.result-recommend').is_hidden()
        assert page.inner_text('#result-tab-growth [data-tab-metric]') in ('추가 육성 불필요', '더 올릴 항목 없음', '지금 편성이 최선', '더 나은 편성 없음', '더 높은 점수 없음')
        page.evaluate('GROW.result.best.clear=tabsBest;growthPaint()')
        result_tabs_audit(page)
    # The recommendation threshold uses the raw probability, not rounded labels.
    page.evaluate('() => {window.tabsBaseline=growthBaseline;}')
    for clear, recommended in [(.4999, True), (.5, False)]:
        page.evaluate('p=>{growthBaseline=()=>({clear:p});growthPaint();}', clear)
        assert page.locator('.result-recommend').is_visible() == recommended
    page.evaluate('growthBaseline=tabsBaseline;growthPaint()')
    page.evaluate("GROW.phase='running';GROW.msg='후보 확인 2/10';growthPaint()")
    result_tabs_audit(page)
    assert '계산 중 · 후보 확인 2/10' in page.inner_text('#result-tab-growth')
    page.click('#result-tab-growth')
    page.evaluate("GROW.phase='error';GROW.errors=['시험용 작업자 오류'];growthPaint()")
    result_tabs_audit(page, 'growth')
    assert '미완료 · 실패' in page.inner_text('#result-tab-growth')
    assert '계산을 끝내지 못했음' in page.inner_text('#growth-result')
    page.evaluate("GROW.phase='done';GROW.errors=[];GROW.msg='';growthPaint()")
    page.click('#result-tab-growth')
    assert '지금' in page.inner_text('#growth-result .mi-verdict') and '맞추면' in page.inner_text('#growth-result .mi-verdict')
    # 예상 턴은 오토 값: 전체 행동 수(ta), 없으면 처치 턴(ttk). 옛 결과에 수동 값(man)이 붙어 있어도 쓰지 않는다
    page.evaluate('window.fixBest=GROW.result.best;window.fixGrowthPaint=growthPaint')
    def turns_audit():
        for auto_turns, manual_turns, expected in [(47, 12, 47), (None, 12, 31), (47, None, 47)]:
            page.evaluate('''([ta,t])=>{GROW.result.best={...fixBest,clear:1,ttk:31,ta,man:{c:1,t}};growthPaint();}''', [auto_turns, manual_turns])
            want = page.evaluate('n=>miNum(n)+"턴"', expected)
            assert page.locator('#growth-result .verdict-stats b').first.inner_text() == want
    turns_audit()
    caught_mutation('''growthPaint=eval('('+fixGrowthPaint.toString().replace("r.best.ta??r.best.ttk","r.best.man?.t??r.best.ttk")+')')''',
                    turns_audit, 'growthPaint=fixGrowthPaint')
    page.evaluate('GROW.result.best=fixBest;growthPaint()')
    assert '기존 대비 전투력 +' in page.inner_text('[data-k="growth-power-total"]')
    assert '스텔라 아카이브' in page.inner_text('[data-k="growth-components"]')
    assert page.locator('#growth-result [data-growth-field]').count() > 4
    assert page.locator('#growth-result [data-growth-field="journey"]').count() > 0
    skills = page.locator('#growth-result [data-growth-field="skills"]').first
    levels = skills.evaluate("e=>GROW.result.snapshot.changes[e.closest('.growth-task-row').dataset.key].changes.skills")
    count = sum(target > levels['before'][key] for key, target in levels['after'].items())
    assert count >= 3
    assert skills.text_content().startswith(f'스킬 {count}종 (+'), skills.text_content()
    skills.tap()
    for key, label in [('basic', '기본'), ('special', '특수'), ('ultimate', '궁')]:
        assert f"{label} {levels['before'][key]}→{levels['after'][key]}" in page.inner_text('#ux-popover')
    assert levels['before']['passive'] == levels['after']['passive']
    assert '패시브' not in page.inner_text('#ux-popover')
    page.keyboard.press('Escape')
    card = page.locator('#growth-result [data-growth-field="journey"]').first
    assert '→' in card.text_content() and '스텔라 아카이브 ' in card.text_content(), card.text_content()
    card.tap()
    assert '이 항목만 목표로' in page.inner_text('#ux-popover')
    assert '→' in page.inner_text('#ux-popover') and '(MAX)' in page.inner_text('#ux-popover')
    assert page.locator('#ux-popover').evaluate('(e)=>{const r=e.getBoundingClientRect();return r.left>=0&&r.right<=innerWidth&&r.bottom<=innerHeight}')
    page.keyboard.press('Escape')
    equip = page.locator('#growth-result [data-growth-field="equip"]').first
    assert equip.text_content().startswith('장비 없음→+15')
    equip.hover()
    assert '세트: ' in page.inner_text('#ux-popover')
    page.keyboard.press('Escape')
    potential = page.locator('#growth-result [data-growth-field="potentials"]').first
    assert potential.text_content().startswith('잠재력 ') and '미습득→1' in potential.text_content()
    potential.tap()
    assert '미습득' in page.inner_text('#ux-popover')
    page.keyboard.press('Escape')
    page.click('#result-tab-growth')
    shot('growth')
    shot('tabs_growth')
    # The extra six alternatives are still selectable on a phone.
    page.click('#result-tab-now')
    alternatives = page.locator('.party[data-party="1"] .alternatives')
    assert alternatives.locator('.qrow').count() == 8
    alternatives.locator('summary').tap()
    pick = alternatives.locator('.alternatives-more [data-pick]').last
    selected_key = pick.get_attribute('data-key')
    pick.tap()
    assert page.locator('.party[data-party="1"]').get_attribute('data-team') == selected_key
    assert page.locator('.alternatives-more').evaluate('(e)=>e.open')
    page.locator('.alternatives-more > summary').tap()
    assert page.locator('.alternatives .qrow:visible').count() == 2
    # Moving the slot feature into a fold must keep the real start control.
    slot = page.locator('#star-link-result')
    assert slot.count() == 1
    slot.locator('summary').first.click()
    assert page.locator('[data-slot-start]').is_visible()
    assert not ctx.errors, ctx.errors
    page.close()
    return True, '16 screenshots; standard recommendation without account, closed seasons, damage/death chips at 320-761px, subtitles, auto turns, 6 review mutations; tabs/skills preserved'


TESTS.append(test_ux_step12)


def test_ux_step3(browser, ctx):
    """Seasonal layout and interactions; deterministic fixtures never contain account data."""
    page = open_page(browser, ctx, '?auto=0&season=force', info=FULL, wait=False,
                     raid_ui=True, season_bypass=False)
    wait_myinfo(page)

    def select(kind):
        page.select_option('#content', value=page.evaluate(f"String(contents.findIndex(c=>c.key==='{kind}'))"))
        settle(page)

    def first_screen(kind):
        page.evaluate('scrollTo(0,0)')
        bounds = page.locator(f'#{kind}-search [data-{ "gs" if kind=="guild" else "cs"}="start"]').bounding_box()
        # 휴대폰 폭에서는 상단 업데이트 공지(c63abbd 에서 복원, 두 줄)가 차지한 높이만큼만 더 허용한다 — 공지가 없으면 원래 기준 그대로.
        # A단계의 필수 모드 띠가 추가한 고정 높이는 공통 탐색 UI로 따로 셈한다.
        # 기존 계절 콘텐츠 본문에 허용한 읽기 높이와 2400px 이동 결함 검출은 유지한다.
        allow = page.evaluate("""() => {const e=document.querySelector('.update-notice');
          const bar=document.querySelector('#mode-strip'),style=bar&&getComputedStyle(bar);
          const nav=bar?.getClientRects().length?bar.getBoundingClientRect().height+parseFloat(style.marginTop)+parseFloat(style.marginBottom):0;
          if(!e||innerWidth>600||!e.getClientRects().length)return nav;
          return nav+e.getBoundingClientRect().height+parseFloat(getComputedStyle(e).marginBottom);}""")
        assert bounds and bounds['y'] >= 0 and bounds['y']+bounds['height'] <= page.viewport_size['height']+allow, (bounds, allow)
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')

    def caught(change, audit, restore):
        page.evaluate(change)
        try:
            audit()
        except AssertionError:
            pass
        else:
            raise AssertionError('UI3 mutation survived: '+change)
        finally:
            page.evaluate(restore)

    select('guild')
    def guild_reference_hidden():
        assert page.locator('[data-k="gd-overview"], [data-k="gd-clear-kpi"], [data-k="gd-score-kpi"], [data-k="gd-summary-table"], [data-k="gd-sim"]').count() == 0
        text = page.locator('#guild-panel').text_content()+page.locator('#guild-extra').text_content()
        assert '기준표' not in text and '시뮬 추정' not in text
    assert page.evaluate('D.guild.sim.ui===false')
    for width, height, suffix in [(1280,900,'d'),(390,844,'m')]:
        page.set_viewport_size({'width':width,'height':height})
        first_screen('guild')
        guild_reference_hidden()
        assert page.locator('#guild-extra select[data-g="level"]').is_hidden()
        page.screenshot(path=os.path.join(ctx.shots,f'ui3_guild_{suffix}.png'),full_page=True)
    caught('D.guild.sim.ui=true;renderGuild()',guild_reference_hidden,'D.guild.sim.ui=false;renderGuild()')
    caught("document.querySelector('#guild-search').style.marginTop='2400px'",lambda:first_screen('guild'),"$('guild-search').style.marginTop=''")
    # 기준표가 남아 있는 legacy 경로에서 두 독립 지표와 도움말을 검사한다.
    page.evaluate("D.guild.search.preset='legacy';D.guild.sim.ui=true;refreshTabs()")
    settle(page)
    assert page.locator('[data-k="gd-summary-table"] tbody tr').count() == 5
    expected = page.evaluate("""() => ({level:GuildView.simBest(D.guild.sim,2)?.level??null,
      score:Math.round(GuildView.simExpect(D.guild,D.guild.sim,2).m)})""")
    def guild_numbers():
        label = 'EX도 어려움' if expected['level'] is None else (str(expected['level'])+'단계' if expected['level'] else 'EX 기본')
        assert page.inner_text('[data-k="gd-clear-kpi"]') == label
        assert page.inner_text('[data-k="gd-score-kpi"]') == format(expected['score'],',')
    guild_numbers()
    caught("document.querySelector('[data-k=gd-clear-kpi]').textContent='99단계'",guild_numbers,'renderGuild()')
    page.locator('[data-k="gd-summary-table"] .ux-help[aria-label="점수 편성·지원 설명"]').first.click()
    assert page.locator('#ux-popover').is_visible() and '지원' in page.inner_text('#ux-popover')
    page.keyboard.press('Escape')
    page.evaluate("D.guild.sim.ui=false;D.guild.search.preset='daily';refreshTabs()")
    settle(page)
    guild_reference_hidden()
    # daily 참고 접힘과 단계·EX 레벨 선택은 설계 §1-4에 따라 직접 편성에서만 보임.
    assert page.locator('#guild-extra').is_hidden()
    page.click('#mode-strip [data-pn-mode="direct"]')
    assert page.locator('#direct-guild-controls #stage').is_visible()
    open_fold(page,'gd-effects')
    page.select_option('#direct-guild-controls [data-g="level"]','6')
    assert page.locator('[data-fold="gd-effects"]').evaluate('e=>e.open')
    assert page.evaluate('GS.sel.level') == 6
    # 선택 효과는 시즌 플래그(sets.ui=false)로 숨김 — 드롭다운 없음, 계산 값은 항상 끔.
    assert page.locator('#guild-extra [data-g="set"]').count() == 0
    assert page.evaluate('gsTiers().every(x=>x===0)')
    page.click('#guild-extra [data-g="best"]')
    assert page.evaluate('gsTiers().every(x=>x===0)')
    page.locator('[data-fold="gd-effects"] > summary').click()
    assert page.locator('[data-gs="coop"]').count()==0
    assert page.evaluate("D.guild.season.id") == current_guild()["season"]["id"]
    assert page.evaluate("D.guild.search.excluded.length===0 && !D.guild.search.banCoop")
    page.click('#mode-strip [data-pn-mode="reco"]')
    assert page.locator('#guild-extra').is_hidden()

    # The real search entry and cancel handlers must stop their workers, with no late result.
    page.evaluate("""() => {window.ui3Created=0;window.ui3Stopped=0;
      window.Worker=class {constructor(){ui3Created++} postMessage(){} terminate(){ui3Stopped++}};}""")
    # Synthetic loader/worker contract: all fixture bosses are supported. Live sim=false remains covered by cosmo_search/auto_level.
    page.evaluate("D.cosmoRaid.bosses.forEach(b=>b.sim=true)")
    for kind, prefix, state in [('guild','gs','GSR'),('cosmo','cs','CSR')]:
        select(kind)
        first_screen(kind)
        if kind=='cosmo':
            assert page.locator('[data-cs="level"]').is_hidden()
            open_fold(page,'cs-options')
            page.select_option('[data-cs="level"]','3')
            page.select_option('[data-cs="mode"]','mean')
            assert page.evaluate("CSR.optLevel===3&&CSR.optMode==='mean'")
            assert page.locator('[data-fold="cs-options"]').evaluate('e=>e.open')
            page.locator('[data-fold="cs-options"] > summary').click()
        count=page.evaluate('ui3Created')
        page.click(f'[data-{prefix}="start"]')
        page.wait_for_function(f"ui3Created>{count}&&{state}.handle!=null")
        action = 'partial' if kind == 'guild' else 'cancel'
        page.click(f'[data-{prefix}="{action}"]')
        page.wait_for_timeout(100)
        assert page.evaluate(f"{state}.phase==='idle'&&{state}.handle===null&&ui3Stopped===ui3Created")

    # Result rendering fixture: the production renderer receives three disjoint teams.
    page.evaluate("""() => {
      const keys=R.filter(s=>MI.profiles.cosmo.results[s.key]?.power>0).slice(0,12).map(s=>s.key);
      const brk=csBreaks()[0];
      const teams=D.cosmoRaid.bosses.map((b,i)=>({boss:b.key,keys:keys.slice(i*4,i*4+4),order:keys.slice(i*4,i*4+4),
        level:i+3,brk:brk?.name||null,brkLv:brk?.level||null,st:{mean:10000+i*1000,top:12000+i*1000,clear:.7,frac:.85,n:20}}));
      Object.assign(CSR,{phase:'done',rows:[{sum:33000,teams}],level:3,reqLevel:3,mode:'mean',fast:false,sig:csSig(),pool:12,combos:1,keep:1,triples:1,runs:20});renderCosmoSearch();
    }""")
    def cosmo_result():
        assert page.inner_text('[data-k="cs-best"] [data-k="cs-sum"]') == '33,000'
        audit=page.evaluate("""() => {const best=document.querySelector('[data-k=cs-best]'),first=best.querySelector('.rowcards').getBoundingClientRect().top;
          return [best.querySelector('[data-k=cs-sum]').getBoundingClientRect().bottom<first,
            best.querySelector('[data-k=cs-boss-summary]').getBoundingClientRect().bottom<=first,
            best.querySelectorAll('[data-k=cs-boss-summary]>.cg-tab').length===3] }""")
        assert all(audit),audit
        assert page.locator('[data-k="cs-best"] .gc').count() == 12
    cosmo_result()
    caught("document.querySelector('[data-k=cs-best] [data-k=cs-sum]').textContent='1'",cosmo_result,'renderCosmoSearch()')
    caught("document.querySelector('[data-k=cs-best] [data-k=cs-table]').append(document.querySelector('[data-k=cs-best] [data-k=cs-boss-summary]'))",cosmo_result,'renderCosmoSearch()')
    for width,height,suffix in [(1280,900,'d'),(390,844,'m')]:
        page.set_viewport_size({'width':width,'height':height})
        page.evaluate('scrollTo(0,0)')
        cosmo_result()
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
        page.screenshot(path=os.path.join(ctx.shots,f'ui3_cosmo_{suffix}.png'),full_page=True)
    assert not ctx.errors,ctx.errors
    page.close()
    return True,'desktop/mobile first-screen action, two metrics, folds/help, cancel both searches, 3-team summary, 4 mutations'


TESTS.append(test_ux_step3)


def test_guild_reference_visibility(browser, ctx):
    """내 정보가 없어도 참고표는 숨김. 현재·보관 시즌 모두 같은 표시 플래그로 복원."""
    from guild_rotation import season_setup
    for sid in (30112, 30111):
        setup = season_setup(sys.modules[__name__], sid) if sid == 30111 else None
        page = open_page(browser, ctx, '?auto=0', info=None, wait=False, setup=setup)
        page.select_option('#content', value=page.evaluate("String(contents.findIndex(c=>c.key==='guild'))"))
        settle(page)
        assert page.evaluate('D.guild.sim.ui===false && D.guild.sim.teams.length>0')
        before = page.evaluate('JSON.stringify(guildOptions())')
        for width in (1280, 390):
            page.set_viewport_size({'width':width,'height':900})
            assert page.locator('[data-k="gd-overview"], [data-k="gd-sim"]').count() == 0
            text = page.locator('#guild-panel').text_content()+page.locator('#guild-extra').text_content()
            assert all(s not in text for s in ('기준표','시뮬 추정','단계·점수 자료 없음'))
            assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
            page.screenshot(path=os.path.join(ctx.shots,f'guild_ref_hidden_{sid}_{width}.png'))
        page.evaluate('D.guild.sim.ui=true;renderGuild()')
        assert page.locator('[data-k="gd-overview"]').count() == 1
        assert page.locator('[data-k="gd-summary-table"] tbody tr').count() == 5
        assert page.locator('[data-k="gd-sim"]').count() == (1 if sid == 30111 else 0)
        assert page.evaluate('JSON.stringify(guildOptions())') == before
        page.evaluate('D.guild.sim.ui=false;renderGuild()')
        assert page.locator('[data-k="gd-overview"], [data-k="gd-sim"]').count() == 0
        assert not ctx.errors, ctx.errors
        page.close()
    return True, 'current/archive, no account, desktop/mobile hidden, true restores, battle options unchanged'


TESTS.append(test_guild_reference_visibility)

from auto_calculation import register as register_auto_calculation
TESTS.extend(register_auto_calculation(sys.modules[__name__]))

from guild_break import register as register_guild_break
TESTS.extend(register_guild_break(sys.modules[__name__]))
from guild_rotation import register as register_guild_rotation, season_setup
TESTS.extend(register_guild_rotation(sys.modules[__name__]))

from growth_all import register as register_growth_all
TESTS.extend(register_growth_all(sys.modules[__name__]))


def test_guild_daily_desktop(browser, ctx):
    from test_guild_daily_ui import flow
    flow(browser, ctx.base, 1280)
    return True, '기본 daily: EX→일반·브레이크·시즌 키·중단·날짜·육성·직접 편성'


def test_guild_daily_mobile(browser, ctx):
    from test_guild_daily_ui import flow
    flow(browser, ctx.base, 390, partial=True)
    return True, '390px daily: 이어서 찾기·부분 중단·미평가·직접 편성·비중복'


TESTS.extend([test_guild_daily_desktop, test_guild_daily_mobile])


def test_public_tone(browser, ctx):
    """Real CSS cascade, responsive notice, folded-history anchor and import copy."""
    page = open_page(browser, ctx, '?auto=0', info=None, wait=False)

    def audit_notice():
        box = page.locator('[data-k="update-notice"]').evaluate('''e=>{
          const s=getComputedStyle(e);return {
            border:parseFloat(s.borderTopWidth),radius:parseFloat(s.borderRadius),
            background:s.backgroundColor,height:e.clientHeight-parseFloat(s.paddingTop)-parseFloat(s.paddingBottom),
            line:parseFloat(s.lineHeight),overflow:e.scrollWidth>e.clientWidth,
            pageOverflow:document.documentElement.scrollWidth>innerWidth,
            length:[...e.textContent.trim()].length,width:innerWidth};}''')
        assert box['border'] > 0 and box['radius'] > 0, box
        assert box['background'] != 'rgba(0, 0, 0, 0)', box
        assert not box['overflow'] and not box['pageOverflow'] and box['length'] <= 60, box
        if box['width'] >= 1000:
            assert box['height'] <= box['line'] + 1, box

    for width in (1280, 1000, 360):
        page.set_viewport_size({'width': width, 'height': 900})
        audit_notice()
        page.screenshot(path=os.path.join(ctx.shots, 'tone_top_%d.png' % width))
    # Reproduce the old CSS reset and prove the browser assertion catches it.
    page.locator('[data-k="update-notice"]').evaluate("e=>e.style.border='0'")
    try:
        audit_notice()
    except AssertionError:
        pass
    else:
        raise AssertionError('notice box mutation survived')
    finally:
        page.locator('[data-k="update-notice"]').evaluate("e=>e.style.removeProperty('border')")
    audit_notice()
    assert '모의 전투 결과라 실제 플레이와 다를 수 있음' in page.inner_text('[data-k="notice"]')
    page.locator('[data-k="update-notice"] a').click()
    assert page.locator('#update-history').evaluate('e=>e.open')
    assert page.evaluate('location.hash') == '#update-history'
    page.evaluate('scrollTo(0,0)')
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.click('#mi-open-import')
    text = page.inner_text('#drawer')
    assert '게임이 켜져 있다면 먼저 완전히 종료' in text
    assert '사이트가 자동으로 열리며 반영됨' in text
    assert page.inner_text('#mi-copy') == '명령 복사'
    page.screenshot(path=os.path.join(ctx.shots, 'tone_import.png'))
    assert not ctx.errors, ctx.errors
    page.close()
    return True, '1280/1000px one line, 360px wrap, box mutation caught, anchor, three phrases, import'


TESTS.append(test_public_tone)


def test_gwen_art(browser, ctx):
    """Official art loads, aligns with title and fits the empty guide at both widths."""
    page = open_page(browser, ctx, '?auto=0', info=None, wait=False)
    page.locator('[data-k="miguide"]').wait_for()
    settle(page)
    for width in (1280, 360):
        page.set_viewport_size({'width': width, 'height': 1400 if width == 360 else 1100})
        settle(page)
        for rel, size in (('icon', 32), ('icon', 512), ('apple-touch-icon', 180)):
            href = page.locator('link[rel="%s"][sizes="%dx%d"]' % (rel, size, size)).get_attribute('href')
            assert href == 'assets/ui_icons/gwen_favicon_%d.png' % size
            response = page.request.get(ctx.base + '/' + href)
            assert response.ok and response.body().startswith(b'\x89PNG\r\n\x1a\n')
        face = page.locator('.site-head h1 .gwen-head')
        art = page.locator('[data-k="miguide"] .gwen-guide-art')
        for img in (face, art):
            assert img.evaluate('e=>e.complete && e.naturalWidth>0')
            assert img.evaluate('e=>getComputedStyle(e).opacity') == '1'
        f, title, a = face.bounding_box(), page.locator('.site-head h1>span').bounding_box(), art.bounding_box()
        assert f['width'] == f['height'] == (28 if width == 360 else 36)
        assert abs(f['y'] + f['height']/2 - title['y'] - title['height']/2) < 1
        assert f['x'] + f['width'] <= title['x']
        assert 120 <= a['height'] <= 160
        assert page.locator('.gwen-guide-art').count() == 1
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        page.screenshot(path=os.path.join(ctx.shots, '_shot_gwen_%d.png' % width))
    # Removing the actual header image must invalidate the rendered-image check.
    face.evaluate("e=>{e.dataset.savedSrc=e.src; e.removeAttribute('src')}")
    assert not face.evaluate('e=>!!e.getAttribute("src") && e.complete && e.naturalWidth>0')
    face.evaluate('e=>{e.src=e.dataset.savedSrc; delete e.dataset.savedSrc}')
    page.wait_for_function('document.querySelector(".gwen-head").naturalWidth>0')
    assert not ctx.errors, ctx.errors
    page.close()
    return True, 'Gwen icons load, title aligned, one opaque guide image, no overflow at 1280/360px'


TESTS.append(test_gwen_art)


def main():
    args = sys.argv[1:]
    shots = None
    if "--shots" in args:
        i = args.index("--shots")
        shots = args[i + 1]
        del args[i:i + 2]
    selected = [t for t in TESTS if not args or any(x in t.__name__ for x in args)]
    if not selected:
        print("FAIL: 시험 필터에 일치하는 항목 없음")
        return 1
    if not shots:
        shots = tempfile.mkdtemp(prefix="pn_shots_")
    os.makedirs(shots, exist_ok=True)
    progress_path = os.path.join(shots, 'e2e-progress.log')
    with open(progress_path, 'w', encoding='utf-8'):
        pass
    def progress(message):
        print(message, flush=True)
        with open(progress_path, 'a', encoding='utf-8') as log:
            log.write(message + '\n')
    low_priority()
    from playwright.sync_api import sync_playwright
    ok_all = True
    with test_server() as base:
        print("서버 PID %d %s, 스크린샷 %s" % (os.getpid(), base, shots), flush=True)
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                for t in selected:
                    progress('RUN ' + t.__name__)
                    ctx = Ctx(base, shots)
                    try:
                        ok, msg = t(browser, ctx)
                    except Exception as ex:
                        ok, msg = False, "오류: %r (위치 %s)" % (ex, [(os.path.basename(f.filename), f.lineno) for f in traceback.extract_tb(ex.__traceback__) if f.filename.startswith(os.path.dirname(__file__))])
                    finally:
                        # Also close pages/workers left behind when an assertion or navigation fails.
                        pending = list(ctx.requests.values())
                        network = list(ctx.network)
                        for context in browser.contexts:
                            context.close()
                    if not ok:
                        msg += " / 콘솔 %s / 실패 요청 %s / 미완료 요청 %s" % (ctx.errors, network, pending)
                        with open(os.path.join(shots, t.__name__ + "_network.json"), "w", encoding="utf-8") as f:
                            json.dump({"base": base, "errors": ctx.errors, "failed": network, "pending": pending}, f, ensure_ascii=False, indent=2)
                    progress("%s %s - %s" % ("PASS" if ok else "FAIL", t.__name__, msg))
                    ok_all = ok_all and ok
            finally:
                browser.close()
    print("ALL", "OK" if ok_all else "FAILED")
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
