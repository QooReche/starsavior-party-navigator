# -*- coding: utf-8 -*-
"""적 데이터 로더(P3 확률 엔진용): rawdata/foe.js(window.__SSD.foe)를 직접 읽어 스테이지 적의 스탯·스킬·패시브·면역을 만든다.

웹용 data/foe_stages.json 은 건드리지 않는다(스킬을 넣으면 웹 용량이 커짐). 스탯 공식은 tools/build_foe.py 의 stats() 와 같다
(tests/p3_test.py 가 foe_stages.json 값과 일치하는지 확인).
스킬: sl(기본기/특수기/궁극기/패시브), tg, dm('공격력×N%'), all(전체), cd(쿨타임), ab(강인도 파괴), ef(구원자와 같은 문법의 효과 줄)."""
import json
import os
import re
from collections import defaultdict

from .. import datafile
from .data import SRC
from .parser import Line, Skill

SKEY = ['hp', 'atk', 'def', 'spd', 'crit', 'critdmg', 'hit', 'evade', 'abs_evade', 'tough']
SK_NST = ['NST_HP', 'NST_ATK', 'NST_DEF', 'NST_TURN_SPEED', 'NST_RATE_CRITICAL', 'NST_RATE_CRITICAL_DAMAGE',
          'NST_RATE_EFFECT_HIT', 'NST_RATE_EFFECT_EVADE', 'NST_RATE_DEFINITE_EFFECT_EVADE', 'NST_SUPER_ARMOR']
RATE = {'NST_NV_RATE_HP': 0, 'NST_NV_RATE_ATK': 1, 'NST_NV_RATE_DEF': 2, 'NST_NV_RATE_TURN_SPEED': 3}
ROLE_EN = {'스트라이커': 'striker', '캐스터': 'caster', '어쌔신': 'assassin', '레인저': 'ranger', '디펜더': 'defender', '서포터': 'supporter'}

_FOE = None


@datafile.cached
def spawn_flags(src=SRC):
    """data/foe_spawn.json(tools/build_foe_spawn.py) -> {'콘텐츠|탭|스테이지': ['웨이브별 칸 표시', ...]}. 없으면 빈 dict"""
    return {**datafile.load('foe_spawn', src, {}).get('stages', {}), **extra_aux(src).get('spawn', {})}


@datafile.cached
def spawn_slots(src=SRC):
    """data/foe_spawn.json -> (slots, deck). slots['콘텐츠|탭|스테이지'] = 웨이브별 칸마다 게임 SpawnPosIndex,
    deck[...] = DeckSlotMax(BATTLE_SLOT_4 가 아닐 때만). 없으면 빈 dict 둘"""
    d, ax = datafile.load('foe_spawn', src, {}), extra_aux(src)
    return {**ax.get('slots', {}), **d.get('slots', {})}, {**ax.get('deck', {}), **d.get('deck', {})}


def foe_auto(src=SRC):
    """data/foe_auto.json(tools/build_foe_auto.py) -> {'foe:유닛[:변형]': {skills, lines}}. 없으면 빈 dict"""
    return datafile.load('foe_auto', src, {}).get('units', {})


def foe_react(src=SRC):
    """data/foe_react.json(tools/build_foe_react.py) -> {'foe:유닛[:변형]': {칸: 규칙}}. 없으면 빈 dict"""
    return datafile.load('foe_react', src, {}).get('units', {})


@datafile.cached
def foe_summon(src=SRC):
    """data/foe_summon.json(tools/build_foe_summon.py) -> {groups: {gid: {slots:[...]}}, stages: {key: {wave_slots:[[...]]}}}"""
    d, ax = datafile.load('foe_summon', src, {}), extra_aux(src)
    return {'groups': {**d.get('groups', {}), **ax.get('summon_groups', {})},
            'stages': {**d.get('stages', {}), **ax.get('summon_stages', {})}}


@datafile.cached
def battle_end(src=SRC):
    """Validated BM_BOSS_KILL stages. Missing data retains the previous all-kill behavior."""
    d = datafile.load('battle_end', src, None)
    return (frozenset(d['boss_kill']) if d is not None else frozenset()) | frozenset(extra_boss_kill(src))


@datafile.cached
def stage_fx_cond(src=SRC):
    """data/stage_fx.json(tools/build_stage_fx.py) -> {'콘텐츠|탭|스테이지': [[속성|None, 직업|None], ...]}(fx 문장 순서). 없으면 빈 표"""
    return datafile.load('stage_fx', src, {}).get('stages', {})


@datafile.cached
def sudden_death(src=SRC):
    """data/sudden_death.json(tools/build_sudden_death.py) -> {'groups': {그룹: 단계표}, 'stages': {'콘텐츠|탭|스테이지': 그룹}}. 없으면 빈 표"""
    d = datafile.load('sudden_death', src, {})
    return {'groups': d.get('groups', {}), 'stages': {**d.get('stages', {}), **extra_aux(src).get('sudden', {})}}


_EXTRA_ON = {}


def load_extra(src=SRC):
    """data/foe_clash.json(tools/build_foe_clash.py)의 격전 적 조각. 없으면 None.
    merge_extra가 부족한 스테이지를 보충한다(조각은 깊은 복사해 붙이므로 캐시 객체는 안 바뀐다)."""
    return datafile.load('foe_clash', src, None)


def merge_extra(raw, frag):
    """여러 조각을 스테이지 단위로 병합한다. 실행 메타가 있는 클라 조각은 설명문보다 우선한다.
    조각 내부 u/s/x 인덱스를 재배치하고 채택된 스테이지의 aux만 가져온다. 반복 병합은 False."""
    if isinstance(frag, (list, tuple)):
        changed = False
        for item in frag:
            changed = merge_extra(raw, item) or changed
        return changed
    if not frag:
        return False
    existing = {(g['k'], t['t'], st['n']): st for g in raw['g'] for t in g['tabs'] for st in t['s']}
    replaced = set()
    groups, accepted = [], set()
    for g in frag['g']:
        new = dict(g, tabs=[])
        for t in g['tabs']:
            stages = []
            for st in t['s']:
                key = (g['k'], t['t'], st['n'])
                native = all(frag['u'][e[0]].get('client_model') for w in st['w'] for e in w)
                prior = existing.get(key)
                already_native = prior is not None and all(raw['u'][e[0]].get('client_model') for w in prior['w'] for e in w)
                if '|'.join(key) not in accepted and (key not in existing or native and not already_native):
                    stages.append(st)
                    accepted.add('|'.join(key))
                    if key in existing:
                        replaced.add(key)
            if stages:
                new['tabs'].append(dict(t, s=stages))
        if new['tabs']:
            groups.append(new)
    if not groups:
        return False
    if frag.get('ak'):
        raise ValueError('조각 ak 가 비어 있지 않으면 이 병합 규칙으로는 부족함')
    so, uo, xo = len(raw['s']), len(raw['u']), len(raw['x'])
    raw['s'] += json.loads(json.dumps(frag['s']))
    raw['x'] += json.loads(json.dumps(frag['x']))
    for u in frag['u']:
        u2 = json.loads(json.dumps(u))
        u2['sk'] = [i + so for i in u['sk']]
        for field in ('lines', 'enforce_self', 'force', 'se'):
            rules = u2.get('rules', {})
            if field in rules:
                def offset(key):
                    si, li = key.split(':')
                    return '%d:%s' % (int(si) + so, li)
                values = rules[field]
                rules[field] = ([offset(k) for k in values] if field == 'force' else
                                {offset(k): v for k, v in values.items()})
        raw['u'].append(u2)
    for g in json.loads(json.dumps(groups)):
        for t in g['tabs']:
            for st in t['s']:
                st['w'] = [[[e[0] + uo] + ([e[1] + xo] if len(e) > 1 else []) for e in w] for w in st['w']]
                for sm in st.get('sm', []):
                    sm[2] = [[a + uo, b + xo, c] for a, b, c in sm[2]]
        dest = next((x for x in raw['g'] if x['k'] == g['k']), None)
        if dest is None:
            raw['g'].append(g)
        else:
            for t in g['tabs']:
                tab = next((x for x in dest['tabs'] if x['t'] == t['t']), None)
                if tab is None:
                    dest['tabs'].append(t)
                else:
                    for st in t['s']:
                        key = (g['k'], t['t'], st['n'])
                        if key in replaced:
                            existing[key].clear()
                            existing[key].update(st)
                        else:
                            tab['s'].append(st)
    # 기존 자료가 있는 스테이지의 aux는 가져오지 않는다. 반복 호출도 위 accepted 관문에서 끝난다.
    aux = raw.setdefault('_extra_aux', {})
    for name, values in frag.get('aux', {}).items():
        selected = {k: v for k, v in values.items() if k in accepted}
        if name == 'summon_groups':
            used = {str(sm[0]) for g in groups for t in g['tabs'] for st in t['s'] for sm in st.get('sm', [])}
            selected = {k: v for k, v in values.items() if k in used}
        aux.setdefault(name, {}).update(json.loads(json.dumps(selected)))
    raw.setdefault('_extra_boss_kill', []).extend(k for k in frag.get('boss_kill', []) if k in accepted)
    return True


def load_foe(src=SRC):
    """foe.js 원본에 격전·장비·코스모 조각의 새 스테이지를 덧붙인 것. 한 번만 읽는다."""
    global _FOE
    if _FOE is None or _FOE[0] != src:
        with open(os.path.join(src, 'rawdata', 'foe.js'), encoding='utf-8') as f:
            s = f.read()
        m = re.search(r'__SSD\.foe=', s)
        d, _ = json.JSONDecoder().raw_decode(s[m.end():])
        _EXTRA_ON[src] = merge_extra(d, load_extra(src))
        extra = datafile.load('foe_cosmo_extra', src, None)
        if extra is not None:
            _EXTRA_ON[src] = merge_extra(d, extra) or _EXTRA_ON[src]
        # 기존 조각의 유닛/스킬 인덱스를 보존하도록 새 장비 조각은 마지막에 붙인다.
        _EXTRA_ON[src] = merge_extra(d, datafile.load('foe_equip', src, None)) or _EXTRA_ON[src]
        _EXTRA_ON[src] = merge_extra(d, datafile.load('foe_extension', src, None)) or _EXTRA_ON[src]
        _FOE = (src, d)
    return _FOE[1]


def extra_aux(src=SRC):
    """병합된 조각의 aux(스폰 표시·소환 그룹·칸 번호). 병합되지 않았으면(없음·데이터북이 이미 반영) 빈 dict."""
    load_foe(src)
    return load_foe(src).get('_extra_aux', {})


def extra_boss_kill(src=SRC):
    """병합된 조각의 스테이지 키('콘텐츠|탭|스테이지') 중 BM_BOSS_KILL 인 것(조각 boss_kill, 클라 BattleMode 기준)."""
    load_foe(src)
    return list(load_foe(src).get('_extra_boss_kill', []))


def foe_stats(raw, u, x, st):
    """tools/build_foe.py stats() 와 같은 공식: b + gw x (L-1), 변형 x.a 의 % 보정은 hp/atk/def/spd 만 곱하고 정수 보정은 더함."""
    L = (x and x.get('lv')) or st.get('lv') or 1
    b = list(u['b'])
    for i in range(3):
        b[i] += u['gw'][i] * (L - 1)
    mul = [1, 1, 1, 1]
    for a in (x or {}).get('a', []):
        k = raw['ak'][a[0]][1]
        v = a[1]
        if k in RATE:
            mul[RATE[k]] += v / 10000
        elif k in SK_NST:
            b[SK_NST.index(k)] += v
    for i in range(4):
        b[i] = int(b[i] * mul[i] + 1e-9)
    return dict(zip(SKEY, b)), L


def _gloss_props(xs):
    """상태 효과 설명 'x' 문자열('공격력% -30% / 2턴') -> (dur, props)"""
    dur, props = None, {}
    for part in (xs or '').split('/'):
        p = part.strip()
        m = re.match(r'^(\d+)턴$', p)
        if m:
            dur = int(m.group(1))
            continue
        for q in p.split(','):
            mm = re.match(r'^(.+?)\s+([+-]?\d+(?:\.\d+)?)%?$', q.strip())
            if mm:
                props[mm.group(1).strip()] = float(mm.group(2))
    return dur, props


_GLOSS = {}


ANY_TURN_TEXT = '누군가 턴 종료 시 턴 수가 차감'   # BUFF_TEMPLET.GlobalTurnCounting=true 인 상태 설명의 공통 문구


def _gloss_entry(e):
    dur, props = _gloss_props(e.get('x'))
    info = dict(kind=e.get('k'), props=props, dur=dur)
    if ANY_TURN_TEXT in (e.get('d') or ''):
        info['clock'] = 'any_turn'
    return info


def gloss(raw=None):
    """상태 효과 이름 -> dict(kind 강화/약화, props, dur). 적 스킬 gl 사전 + 데이터북 dict.eff 의 사용 예. 무작위 효과(〈데드 스핀〉: [...] 중 1개) 해석용"""
    raw = load_foe() if raw is None else raw
    key = id(raw)
    if key not in _GLOSS:
        g = {}
        for s in raw['s']:
            for e in s.get('gl') or []:
                if e.get('n') and e['n'] not in g:
                    g[e['n']] = _gloss_entry(e)
        _GLOSS[key] = (raw, g)  # 원본도 보유하여 id 재사용을 막음
    return _GLOSS[key][1]


def immunity_signature(raw, ui, xi):
    u = raw['u'][ui]
    return [u['n'], u['b'], [raw['s'][i]['n'] for i in u['sk']],
            raw['x'][xi] if xi is not None else None]


def immune_names(raw, ui, xi=None):
    key = 'foe:%d' % ui + (':%d' % xi if xi is not None else '')
    row = datafile.load('foe_immunity', SRC, {}).get('units', {}).get(key)
    if row is not None and row['signature'] == immunity_signature(raw, ui, xi):
        return list(row['names'])
    return [i['n'] for i in raw['u'][ui].get('im', [])]


class FoeDef:
    """적 1체 정의 — 구원자 UnitDef 와 같은 모양(stats/skills/lines/passive/nb/role/element)이라 같은 시전 경로를 탄다.
    stats 단위: hp/atk/def/spd 정수, cr/cd/eh/er/der 1/10000(구원자와 같음), sa = 강인도."""
    is_foe = True

    def __init__(self, raw, ui, xi=None, st=None, stats_override=None, key_override=None):
        u = raw['u'][ui]
        x = raw['x'][xi] if xi is not None else None
        st = st or {}
        self.ui, self.xi = ui, xi
        self.key = 'foe:%d' % ui + (':%d' % xi if xi is not None else '')
        if key_override is not None:
            self.key = key_override
        self.name = u['n']
        self.id, self.variant = ui, '적'
        self.role = u['r']
        self.element = (x and x.get('el')) or u['el']
        self.grade = '보스' if ((x and x.get('b')) or u['g'] == '보스') else ('정예' if ((x and x.get('e')) or u['g'] == '정예') else '일반')
        self.boss = self.grade == '보스'
        self.attack_kind = u['k']
        s, L = foe_stats(raw, u, x, st)
        self.level = L
        self.stats = dict(hp=s['hp'], atk=s['atk'], **{'def': s['def']}, spd=s['spd'], cr=s['crit'], cd=s['critdmg'],
                          eh=s['hit'], er=s['evade'], der=s['abs_evade'], sa=s['tough'])
        from .hit_stats import rates
        self.stats['hit'], self.stats['evade'] = rates(raw, u, x)
        if stats_override:
            self.stats.update(stats_override)
        self.immune = set(immune_names(raw, ui, xi))
        self.skills, self.trigger_skills, self.lines, self.unmodeled = {}, {}, [], []
        self.desc = {}          # 스킬 칸 -> 설명문(자동 지정 대상 규칙을 읽을 때, mc.auto_rule)
        self.passive = defaultdict(float)
        self.nb = {}
        self.manual = None
        self.gear_atkp = 0.0
        self.effect_info = {}
        self.client_model = u.get('client_model')
        self.native_se = bool(u.get('native_se'))
        self.native_chain = {}
        from .boss_registry import monster_behaviors
        self.boss_behaviors = monster_behaviors(self.name, self.client_model)
        self.client_skills, self.client_se = {}, {}
        self.client_cards = {}
        client_auto, client_lines, client_force, client_react = {}, {}, set(), {}
        for si in u['sk']:
            sd = raw['s'][si]
            for e in sd.get('gl') or []:
                if e.get('n'):
                    info = _gloss_entry(e)
                    # 일반형도 명시해야 동명 전역형의 전체 사전 값으로 대체되지 않는다.
                    info.setdefault('clock', 'owner_turn')
                    self.effect_info[e['n']] = info
            slot = sd['sl']
            self.desc[slot] = (self.desc.get(slot, '') + ' ' + (sd.get('d1') or '')).strip()
            dm = sd.get('dm') or ''
            mm = re.match(r'^공격력×([\d.]+)%$', dm)
            cf = [round(float(mm.group(1)) * 100), 0, 0, 0] if mm else [0, 0, 0, 0]
            sk = Skill(dict(sl=slot, n=sd['n'], ty=sd['ty'], tg=sd['tg'], act='공격' if mm else '비공격', cf=cf,
                            all=sd.get('all'), cd=sd.get('cd'), nv=0))
            sk.ab = sd.get('ab') or 0
            src = 'passive' if slot == '패시브' else ('trigger' if sd['ty'] == '트리거' else 'active')
            if src == 'active' and not sd.get('replacement'):
                self.skills[slot] = sk
            elif src == 'trigger':
                self.trigger_skills[slot] = sk
            if dm and not mm:
                self.unmodeled.append('적 피해 계수 형식 미해석: %s' % dm)
            parsed = [Line(raw_line, slot, src) for raw_line in sd.get('ef') or []]
            self.client_cards[sk.name] = (sk, parsed)
            if src == 'trigger' and sd.get('react'):
                client_react[slot] = sd['react']
                if sd.get('auto'):
                    sk.client_auto = sd['auto']['rows']     # 예약 실행 때 자동 대상 재선정(NKM:9146-9153)
            if not sd.get('replacement'):
                self.lines.extend(parsed)
            if sd.get('id'):
                self.client_skills[sd['id']] = sk
                if src == 'active':
                    sk.semantic_lines = parsed
                if sd.get('auto'):
                    client_auto[slot] = sd['auto']
            for se in sd.get('se', []):
                key = (slot, se['ef'])
                meta = se['meta']
                self.client_se[key] = meta
                if meta.get('chain'):
                    self.native_chain[key] = meta['chain']
                if meta.get('auto'):
                    client_lines[key] = meta['auto']
                if meta.get('force'):
                    client_force.add(key)
                info = meta.get('buff', {})
                if info.get('name'):
                    self.effect_info.setdefault(info['name'], {}).update(info)
                for ln in parsed:
                    if ln.raw == se['ef']:
                        if sd.get('id', '').startswith('NKM_UNIT_MON_BOSS_PASSIVE') and meta.get('native'):
                            ln.eff['boss_passive'] = sd['id']
                        if meta.get('after_active'):
                            ln.eff.update(native_se=True, native_after=True)
                        if meta.get('damage_type'):
                            ln.eff['damage_type'] = meta['damage_type']
                        if meta.get('cool_reset'):
                            ln.eff['reset'] = True
                        if meta.get('op'):
                            ln.eff = dict(kind='cosmo', meta=meta)
                        elif ln.eff['kind'] == 'buff':
                            if meta.get('native'):
                                ln.eff['native_flags'] = any(info.get(k) for k in ('immortal', 'debuff_ban', 'speed_zero', 'armor_ban'))
                            if info.get('unlimited'):
                                ln.eff['max'] = float('inf')
                            if ln.eff.get('times', 1) > 1:
                                ln.eff['repeat_buff'] = True
                            # 수명 0은 같은 시전 끝에서 사라지는 표지(NKM:16374-16405).
                            if ln.eff.get('dur') == 0:
                                ln.eff['dur'] = None
        self.spd_base = self.stats['spd']
        if _EXTRA_ON.get(SRC) or any(_EXTRA_ON.values()):
            # 조각(data/foe_clash.json)으로 들어온 유닛: 효과 줄로 만들지 못한 SE 행을 지원 보고(mc.support_report)에 올린다
            skill_names = {raw['s'][si]['n'] for si in u['sk']}
            for um in (load_extra(next(k for k, v in _EXTRA_ON.items() if v)) or {}).get('unmodeled', []):
                if self.name in um.get('units', ()) and um.get('skill_name') in skill_names:
                    self.unmodeled.append('격전 의뢰 효과 미반영: %s — %s' % (um['skill_name'], um.get('reason', '')))
        # 적 반응(트리거) 스킬 발동 조건(mc.foe_react): 칸 -> {timing, conds, target}
        from .foe_client import attach
        react_data = {**(foe_react().get(self.key) or {}), **attach(self), **client_react}
        if self.native_se:
            self.client_sequential_events = ('battle_start', 'wave_start', 'own_pre', 'own_post', 'hit_self', 'prehit_ally')
        if any(ln.eff.get('boss_passive') for ln in self.lines):
            self.client_sequential_events = ('own_pre', 'own_post', 'enemy_ts', 'foe_pre_na', 'foe_post_any',
                                             'prehit_self', 'hit_self')
        self.react = {}
        for slot, tsk in self.trigger_skills.items():
            if slot in react_data:
                self.react[slot] = react_data[slot]
            else:
                self.unmodeled.append('적 트리거 스킬 미반영: %s' % tsk.name)
        # 게임 자동 대상 규칙(mc.foe_auto): 스킬 칸 -> 규칙 행, (칸, 효과 줄 원문) -> 효과 줄 자동 대상. 같은 원문에 다른 규칙이면 버림
        rules = u.get('rules') or foe_auto().get(self.key) or {}
        self.khan_added_enforce = rules.get('khanAdded',False)
        self.se_meta = {}
        for k,target_type in rules.get('se',{}).items():
            si,li = map(int,k.split(':'));sd=raw['s'][si]
            self.se_meta[(sd['sl'],sd['ef'][li])] = target_type
        self.auto = rules.get('skills', {})
        self.skill_order = rules.get('order', ())
        self.auto_lines, clash = {}, set()
        for k, spec in rules.get('lines', {}).items():
            si, li = (int(x) for x in k.split(':'))
            sd = raw['s'][si]
            key = (sd['sl'], (sd.get('ef') or [])[li])
            if key in self.auto_lines and self.auto_lines[key] != spec:
                clash.add(key)
            self.auto_lines[key] = spec
        for key in clash:
            del self.auto_lines[key]
        # SE 행 ForceApplyEffect 인 효과 줄(mc.se_force_apply): (칸, 효과 줄 원문)
        self.force_lines = set()
        for k in rules.get('force', ()):
            si, li = (int(x) for x in k.split(':'))
            sd = raw['s'][si]
            self.force_lines.add((sd['sl'], (sd.get('ef') or [])[li]))
        # 자신이 시전하는 추가 발동(BI_ENFORCE)의 적 대상 규칙(mc.self_enforce_target): (칸, 효과 줄 원문) -> {slot, eat, f, cool, cond}
        self.enforce_self, clash = {}, set()
        for k, spec in rules.get('enforce_self', {}).items():
            si, li = (int(x) for x in k.split(':'))
            sd = raw['s'][si]
            key = (sd['sl'], (sd.get('ef') or [])[li])
            if key in self.enforce_self and self.enforce_self[key] != spec:
                clash.add(key)
            self.enforce_self[key] = spec
        for key in clash:
            del self.enforce_self[key]
        self.auto.update(client_auto)
        self.auto_lines.update(client_lines)
        self.force_lines.update(client_force)
        self.enforce_self.update({key: meta['enforce_self'] for key, meta in self.client_se.items()
                                  if 'enforce_self' in meta})


def find_raw_stage(content, tab, name, src=SRC):
    """(콘텐츠 key, 탭 이름, 스테이지 이름) -> foe.js 의 스테이지 원본 dict"""
    raw = load_foe(src)
    for g in raw['g']:
        if g['k'] != content:
            continue
        for t in g['tabs']:
            if t['t'] != tab:
                continue
            for s in t['s']:
                if s['n'] == name:
                    return s
    raise KeyError((content, tab, name))


def stage_waves(content, tab, name, src=SRC):
    """스테이지 -> (스테이지 원본, 웨이브 목록[ [FoeDef, ...], ... ]). 웨이브 안 순서 = 원본 순서(배치 칸)."""
    raw = load_foe(src)
    st = find_raw_stage(content, tab, name, src)
    key = '%s|%s|%s' % (content, tab, name)
    flags = spawn_flags(src).get(key)
    # 소환 데이터(칸·쿨 플래그·속성)
    sm_data = foe_summon(src) if st.get('sm') else None
    stage_slots = (sm_data['stages'].get(key) or {}).get('wave_slots') if sm_data else None
    game_slots, decks = spawn_slots(src)
    game_slots = stage_slots or game_slots.get(key)
    deck = decks.get(key, 'BATTLE_SLOT_4')
    waves = []
    for wi, w in enumerate(st['w']):
        row = []
        for pi, e in enumerate(w):
            ui, xi = e[0], (e[1] if len(e) > 1 else None)
            d = FoeDef(raw, ui, xi, st)
            # 배치의 시작 쿨 표시(A·S·H·B·N). 없으면 None -> 엔진이 등급 규칙으로 대신함(mc.enemy_spawn)
            d.spawn = flags[wi][pi] if flags and wi < len(flags) and pi < len(flags[wi]) else None
            # 게임 칸 번호(소환 스테이지: BattleScript SpawnPosIndex, 그 외: 배열 순서)
            d.slot = stage_slots[wi][pi] if stage_slots and wi < len(stage_slots) and pi < len(stage_slots[wi]) else pi
            # 게임 칸 번호(수호자 동률 판정용, mc.guard_tie): 소환 칸 또는 배치 SpawnPosIndex. 모르면 None
            d.game_slot = game_slots[wi][pi] if game_slots and wi < len(game_slots) and pi < len(game_slots[wi]) else None
            d.game_deck = deck
            row.append(d)
        waves.append(row)
    # 소환 그룹을 소환자에 부착
    if st.get('sm') and sm_data:
        groups = sm_data.get('groups', {})
        for gid_raw, summoner_name, unit_list in st['sm']:
            gid = str(gid_raw)
            group = groups.get(gid)
            if not group:
                continue
            # sm unit_list [[ui, xi, count], ...] 를 펼쳐서 SUMMON_TEMPLET slots 순서와 대응
            expanded = []
            for ui, xi, count in unit_list:
                for _ in range(count):
                    expanded.append((ui, xi))
            summon_slots = []
            for i, slot_spec in enumerate(group['slots']):
                if i >= len(expanded):
                    break
                s_ui, s_xi = expanded[i]
                sd = FoeDef(raw, s_ui, s_xi, st)
                sd.spawn = slot_spec['flag']
                sd.slot = slot_spec['pos']
                sd.game_slot, sd.game_deck = slot_spec['pos'], deck
                if slot_spec.get('element'):
                    sd.element = slot_spec['element']
                summon_slots.append({'pos': slot_spec['pos'], 'foe_def': sd})
            summon_group = {'group_id': gid, 'slots': summon_slots}
            # 웨이브에서 소환자 이름이 같은 적에 부착
            for wave in waves:
                for d in wave:
                    if d.name == summoner_name:
                        if not hasattr(d, 'summon_groups'):
                            d.summon_groups = []
                        d.summon_groups.append(summon_group)
    return st, waves


# 스테이지 효과(fx) 문장 -> 적 능력치 보정(가정: fx 는 그 스테이지의 적에게 적용). 모르는 문장은 미지원 목록에 남긴다.
FX_RULES = [
    (r'^방어력이 (\d+)% 증가합니다\.$', '방어력%'),
    (r'^공격력이 (\d+)% 증가합니다\.$', '공격력%'),
    (r'^생명력이 (\d+)% 증가합니다\.$', '생명력%'),
    (r'^속도가 (\d+)% 증가합니다\.$', '속도%'),
    (r'^치명타 확률이 (\d+)% 증가합니다\.$', '치명타 확률'),
    (r'^치명타 피해가 (\d+)% 증가합니다\.$', '치명타 피해'),
    (r'^효과 저항이 (\d+)% 증가합니다\.$', '효과 저항'),
    (r'^효과 적중이 (\d+)% 증가합니다\.$', '효과 적중'),
    (r'^받는 피해량이 (\d+)% 감소합니다\.$', '받는 피해 감소'),
    (r'^단일 공격으로 주는 피해량이 (\d+)% 증가합니다\.$', '단일 대상 피해 증가'),
    (r'^전체 공격으로 주는 피해량이 (\d+)% 증가합니다\.$', '전체 대상 피해 증가'),
]


def parse_fx(texts):
    """-> (props{이름: 값(%)}, 미해석 문장 목록)"""
    props, unknown = {}, []
    for t in texts or []:
        for pat, key in FX_RULES:
            m = re.match(pat, t.strip())
            if m:
                props[key] = props.get(key, 0.0) + float(m.group(1))
                break
        else:
            unknown.append(t)
    return props, unknown
