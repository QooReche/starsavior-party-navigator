"""PC 27438453 작전·회랑 조각. 기존 스킬은 이전 배치로 ID를 대조하고 신규 SE만 변환."""
import argparse
from collections import defaultdict
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from battlesim.fileio import atomic_json
from battlesim.starsavior.foe import SK_NST, RATE
from tools.build_cosmo_raid import ATK_KIND
from tools.build_foe_auto import unit_rules
from tools.build_foe_clash import ELEM, ROLE, SeConverter, clean_markup, spawn_flag
from tools.build_foe_cosmo import ClientTables
from tools.build_foe_equip import databook
from tools.build_foe_spawn import CLO
from tools.client_se import convert_skill
from tools.tables import jsonc, rows


def locations(tb, raw):
    """연결 키는 탭·단계와 웨이브 내 위치. 같은 이름의 다른 스킬을 섞지 않음."""
    old = {(g['k'], t['t'], s['n']): s for g in raw['g'] for t in g['tabs'] for s in t['s']}
    tabs = {r['BattleTabID']: tb.ko(r['BattleTabName']) for r in rows(tb.t/'CLIENT_BATTLE_TAB_TEMPLET.json')}
    for kind in ('NORMAL', 'CLOISTER'):
        for r in rows(tb.t/f'CLIENT_BATTLE_TEMPLET_{kind}.json'):
            key = r['BattleStrID']
            op = re.fullmatch(r'NORMAL_BATTLE_OPERATION_NORMAL_SECTOR(\d+)_(\d+)', key)
            clo = re.fullmatch(r'NORMAL_BATTLE_CLOISTER_(\w+)_(\d+)', key)
            if op:
                sec, num = map(int, op.groups())
                if sec < 36:
                    continue
                loc = 'op', tabs[r['BattleTabId']], f'SECTOR {sec}-{num}'
                new = sec >= 46
            elif clo:
                sec = None
                group, num = clo[1], int(clo[2])
                if num < 350:
                    continue
                loc = 'clo', next(k for k, v in CLO.items() if v == group), f'FLOOR {num}'
                new = num > (600 if group == 'INTERSTELLAR' else 500)
            else:
                continue
            previous = old.get(loc)
            if not new and (not previous or previous.get('bp') != r['BattlePower']):
                continue
            script = jsonc(tb.t/'plain'/r['BattleTempletFileName'].replace('.txt', '.json'))['Data']
            waves = [w['TeamBSpawnList'] for w in script['Waves']]
            yield loc, sec, r, waves, previous


def build(tables):
    tb, raw = ClientTables(tables), databook()
    index = defaultdict(set)
    pending = []
    for loc, sec, r, waves, prev in locations(tb, raw):
        if prev is None:
            pending.append((loc, sec, r, waves))
            continue
        for wave, entries in zip(waves, prev['w'], strict=True):
            for sp, entry in zip(wave, entries, strict=True):
                u = tb.units[sp['UnitStrId']]
                old = raw['u'][entry[0]]
                ids = u['m_listSkill']
                if old['n'] != tb.ko(u['m_UnitNameString']) or len(ids) != len(old['sk']):
                    continue
                for sid, i in zip(ids, old['sk']):
                    if raw['s'][i]['n'] == tb.ko(tb.skill[sid]['m_SkillName']):
                        index[sid].add(i)
    # Passive 14 uses two distinct IDs with the same Korean string.
    tb.strings['BI_NAME_BOSS_COMMON_PASSIVE3_04'] = {'ko': '탐식하는 공허(보호막 확인)'}
    conv = SeConverter(tb)
    conv.native = True
    bnames = {k: tb.buff_name(k) for k in tb.buff}
    aux = dict(slots={}, spawn={}, sudden={})
    out = dict(u=[], s=[], x=[], ak=[], g=[], aux=aux, boss_kill=[])
    units, skills, variants = {}, {}, {}
    groups = defaultdict(dict)
    aks = {a[1]: i for i, a in enumerate(raw['ak'])}

    def skill(sid):
        if sid in skills:
            return skills[sid]
        if re.fullmatch('NKM_UNIT_MON_BOSS_PASSIVE1[2-6]', sid):
            sk = tb.skill[sid]
            lv, = tb.level[sk['SkillLevelGroup']]
            ef, gl, se = convert_skill(tb, conv, lv)
            item = dict(id=sid, sl='패시브', ty='패시브', tg='자신', n=tb.ko(sk['m_SkillName']),
                        d1=clean_markup(tb.ko(lv['SkillLevelDesc'])), ef=ef, gl=gl, se=se)
        else:
            if len(index[sid]) != 1:
                raise ValueError((sid, index[sid]))
            i, = index[sid]
            item = dict(raw['s'][i])
            if item['n'] in ('공허 광선', '데스 레이'):
                lv, = tb.level[tb.skill[sid]['SkillLevelGroup']]
                item['d1'] = clean_markup(tb.ko(lv['SkillLevelDesc']))
        skills[sid] = len(out['s'])
        out['s'].append(item)
        return skills[sid]

    def unit(uid):
        if uid in units:
            return units[uid]
        r = tb.units[uid]
        st = tb.stat[r['m_StatStrID']]
        base = st['m_StatData']
        growth = tb.per_level[st['m_StatAddPerLevelStrID']]
        group = tb.immune_info.get(r.get('ImmuneInfoId'), {}).get('ImmuneGroupId', r.get('ImmuneGroupId'))
        immune = dict.fromkeys(tb.ko(im.get('ImmuneBuffName')) or tb.buff_name(bid)
                               for im in tb.immune.get(group, []) for bid in im['ImmuneBuffIdList'])
        u = dict(n=tb.ko(r['m_UnitNameString']), ti=tb.ko(r.get('m_UnitTitleString')),
                 g={'NUG_BOSS':'보스','NUG_ELITE':'정예','NUG_NORMAL':'일반'}[r['NKM_UNIT_GRADE']],
                 r=ROLE[r['m_NKM_UNIT_ROLE_TYPE']], el=ELEM[r['NKM_UNIT_ADJUST_TYPE']], k=ATK_KIND[r['UnitAttackTagType']],
                 b=[base.get(k, 0) for k in SK_NST], gw=[growth.get(k, 0) for k in SK_NST[:3]],
                 hit=base.get('NST_RATE_HIT', 0), evade=base.get('NST_RATE_EVADE', 0),
                 im=[dict(n=n) for n in immune], sk=[skill(s) for s in r['m_listSkill']])
        se = {s: [tb.se[e] for e in tb.level[tb.skill[s]['SkillLevelGroup']][0].get('SkillLevelSE', [])]
              for s in r['m_listSkill']}
        rules = unit_rules(u, out, r, tb.skill, tb.auto_skill, tb.auto_target, se, bnames)
        if any(rules.values()):
            u['rules'] = rules
        units[uid] = len(out['u'])
        out['u'].append(u)
        return units[uid]

    def entry(sp):
        x = {}
        if sp.get('IsBoss'):
            x['b'] = 1
        if sp.get('IsElite'):
            x['e'] = 1
        if sp.get('ChangeAdjustType'):
            x['el'] = ELEM[sp['ChangeAdjustType']]
        for k, v in sp.get('AddStatData', {}).items():
            if k not in SK_NST and k not in RATE:
                raise ValueError(k)
            x.setdefault('a', []).append([aks[k], v])
        if str(x) not in variants:
            variants[str(x)] = len(out['x'])
            out['x'].append(x)
        return [unit(sp['UnitStrId']), variants[str(x)]]

    for loc, sec, r, waves in pending:
        kind, tab, name = loc
        key = '|'.join(loc)
        t = groups[kind].setdefault(tab, dict(t=tab, s=[]))
        if sec:
            t['sec'] = sec
        t['s'].append(dict(n=name, lv=r['BattleLevel'], bp=r['BattlePower'],
                           w=[[entry(sp) for sp in w] for w in waves]))
        aux['slots'][key] = [[sp['SpawnPosIndex'] for sp in w] for w in waves]
        aux['spawn'][key] = [''.join(spawn_flag(sp) for sp in w) for w in waves]
        aux['sudden'][key] = str(r['SuddenDeathId'])
        if r['BattleMode'] == 'BM_BOSS_KILL':
            out['boss_kill'].append(key)
        elif r['BattleMode'] != 'BM_ALL_KILL':
            raise ValueError(key)
    out['g'] = [dict(k=k, tabs=list(tabs.values())) for k, tabs in groups.items()]
    return out


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--tables', required=True)
    result = build(Path(ap.parse_args().tables))
    atomic_json(ROOT/'data/foe_extension.json', result)
    print(len(result['aux']['slots']), len(result['u']), len(result['s']))
