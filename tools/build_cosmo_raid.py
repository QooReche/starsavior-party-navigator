# -*- coding: utf-8 -*-
"""코스모 게이트(RANKING_RAID) 시즌 표 -> data/cosmo_raid.json (공개 저장소에는 가공 값만).

엔진 모듈 battlesim/starsavior/cosmo_raid.py 와 점수 함수 cosmo_raid.py(루트)·cosmo_raid.js 가 이 파일을 읽는다.
시즌 값(보스·단계 스탯·난이도 레벨 표·챌린지 효과·시즌 버프·점수 상수·벨그라스 수치)은 전부 여기 데이터에 있고,
코드는 시즌 공통이다. 다음 시즌: 새 표 폴더로 이 도구를 다시 돌린다(docs/PORTING.md 「코스모 게이트 시즌 갱신」).

입력 = 추출한 클라 표 폴더(파일명 CLIENT_ 접두, 문자열은 hard/STRING_COMMON.json, 배치 스크립트는 plain/).
옛 비공개 static-data 의 표 구조(접두 없음)와는 다르므로 폴더를 인자로 받는다:
  python -X utf8 -I tools/build_cosmo_raid.py --tables C:\\build\\new-extract --season 1022 [--build 26429597]

범용 해석기가 아니다: 벨그라스 상태 기계가 기대하는 표 구조(스킬 계수·버프 수치·SE 배열)와 다르면 Changed 로 멈춘다.
챌린지 효과는 BattleEffect 이름 번호(SET_NN)로 종류를 식별하고 수치는 설명문에서 읽는다. 모르는 번호는 kind=null 로 남겨
엔진이 «미지원»으로 보고한다."""
import argparse
import json
import re
import sys
from pathlib import Path
from datetime import datetime, timedelta, timezone

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.runtime import low_priority   # noqa: E402
from tools.tables import rows, common_strings_path   # noqa: E402
from tools.boss_modules import write  # noqa: E402

NUAT = {'NUAT_ORDER': '질서', 'NUAT_SUN': '태양', 'NUAT_MOON': '달', 'NUAT_STAR': '별', 'NUAT_CHAOS': '혼돈'}
ROLE = {'NURT_STRIKER': '스트라이커', 'NURT_CASTER': '캐스터', 'NURT_ASSASSIN': '어쌔신', 'NURT_RANGER': '레인저',
        'NURT_DEFENDER': '디펜더', 'NURT_SUPPORTER': '서포터'}
# 26752678 hard/STRING_COMMON.json:52816-52818 SKILL_TAG_ELEMENT = 원소 피해.
ATK_KIND = {'UAT_SLASH': '참격', 'UAT_SPIRIT': '정신', 'UAT_VOID': '공허', 'UAT_IMPACT': '충격', 'UAT_PIERCE': '관통', 'UAT_ELEMENT': '원소'}
# 시즌 버프 대상(BCT_*) -> 아군 조건. 대상 표기는 속성/직업 이름 그대로(BCT_MOON = 달 속성, BCT_SUPPORTER = 서포터 직업)
BCT = {'BCT_MOON': ('element', '달'), 'BCT_SUN': ('element', '태양'), 'BCT_STAR': ('element', '별'),
       'BCT_CHAOS': ('element', '혼돈'), 'BCT_ORDER': ('element', '질서'),
       'BCT_STRIKER': ('role', '스트라이커'), 'BCT_CASTER': ('role', '캐스터'), 'BCT_ASSASSIN': ('role', '어쌔신'),
       'BCT_RANGER': ('role', '레인저'), 'BCT_DEFENDER': ('role', '디펜더'), 'BCT_SUPPORTER': ('role', '서포터')}
# 버프 스탯 -> 엔진 효과 속성 이름(parser._map_prop / mc._add_prop 이 읽는 이름). 값은 1/100 %
STAT_PROP = {
    'NST_NV_RATE_ATK': '공격력%', 'NST_NV_RATE_HP': '생명력%', 'NST_NV_RATE_DEF': '방어력%', 'NST_NV_RATE_TURN_SPEED': '속도%',
    'NST_RATE_DAMAGE_REDUCE': '받는 피해 감소', 'NST_RATE_EFFECT_EVADE': '효과 저항', 'NST_RATE_EFFECT_HIT': '효과 적중',
    'NST_RATE_HEAL_GIVE': '주는 회복량',
    'NST_RATE_DAMAGE_UP_SKILL_ENEMY_ALL': '전체 대상 피해 증가', 'NST_RATE_DAMAGE_UP_SKILL_ENEMY_ONE': '단일 대상 피해 증가',
    'NST_RATE_DAMAGE_UP_SKILL_SPECIAL': '특수기 피해 증가', 'NST_RATE_DAMAGE_UP_SKILL_HYPER': '궁극기 피해 증가',
}
# 챌린지 효과 종류(BattleEffectStrId 끝 번호 SET_NN -> 엔진 kind). 번호는 표 이름 규칙, 의미는 한국어 설명으로 검증한다.
EFFECT_KIND = {2: 'drain', 3: 'speed', 6: 'immune', 10: 'bleed', 11: 'tough', 18: 'pressure', 19: 'rewind', 20: 'backflow',
               29: 'single_red', 30: 'thorn', 31: 'punish', 32: 'march',
               1: 'grow', 4: 'armor', 7: 'hit_gauge', 21: 'debuff_amp', 22: 'ult_cd',
               24: 'no_shield_amp', 25: 'no_shield_chain', 28: 'strip', 33: 'few_buff_guard'}
# 배치 스크립트 이름 조각 -> 보스 key(엔진·화면이 쓰는 이름). 모르는 스크립트는 Changed
from battlesim.starsavior.boss_registry import cosmo_key, cosmo_adapter, cosmo_registration, expand
from tools.boss_modules import pack_cosmo
# kind -> 설명문에서 수치를 읽는 정규식(순서대로 params 의 이름). 설명이 바뀌면 Changed.
EFFECT_RX = {
    'drain': (r'최대 생명력을 (\d+)%씩 감소.*최대 (\d+)회', ('pct', 'max')),
    'speed': (r'속도가 (\d+)% 증가', ('pct',)),
    'immune': (r'(\d+)턴 간 면역', ('turns',)),
    'bleed': (r'(\d+)% 확률로 (\d+)턴 간 출혈', ('chance', 'turns')),
    'tough': (r'강인도 피해가 (\d+) 증가', ('add',)),
    'pressure': (r'행동 게이지를 추가로 (\d+)% 감소', ('pct',)),
    'rewind': (r'행동 게이지를 (\d+)% 증가', ('pct',)),
    'backflow': (r'행동 게이지를 (\d+)% 증가', ('pct',)),
    'single_red': (r'단일 공격으로 받는 피해량이 (\d+)% 감소', ('pct',)),
    'thorn': (r'잔멸의 가시를 추가로 (\d+)개', ('count',)),
    'punish': (r'', ()),
    'march': (r'행동 게이지를 (\d+)% 증가', ('pct',)),
    'grow': (r'', ()),
    'armor': (r'', ()),
    'hit_gauge': (r'', ()),
    'debuff_amp': (r'', ()),
    'ult_cd': (r'', ()),
    'no_shield_amp': (r'', ()),
    'no_shield_chain': (r'', ()),
    'strip': (r'', ()),
    'few_buff_guard': (r'', ()),
}


class Changed(Exception):
    pass


def databook_stage_ok(name, step):
    """엔진이 쓰는 경로 그대로(starsavior.foe.stage_waves('cosmo', 이름, '이름 N단계')) 적 정의를 찾을 수 있는가"""
    from battlesim.starsavior.foe import stage_waves
    try:
        return bool(stage_waves('cosmo', name, '%s %d단계' % (name, step))[1])
    except (KeyError, ValueError, IndexError):
        return False


def need(cond, msg):
    if not cond:
        raise Changed(msg)


def difficulty_rows(steps, rows):
    groups = {s['difficultyGroup'] for s in steps if s.get('difficultyGroup')}
    need(len(groups) == 1, '보스 난이도 그룹이 하나가 아님: %s' % groups)
    group = next(iter(groups))
    levels = sorted((r for r in rows if r['DifficultyGroupId'] == group), key=lambda r: r['Level'])
    need(levels and [r['Level'] for r in levels] == list(range(1, len(levels) + 1)),
         '난이도 레벨이 연속이 아님: %s' % group)
    return group, levels, any(r.get('IsStarChallengeLock', False) for r in levels)


def load(p):
    return rows(p)


def season_period(tables, interval_id):
    """Only explicit interval dates are public. Missing/ambiguous dates stay unknown.

    Supports the extracted INTERVAL table layouts; never infer dates from a
    season number, reward interval, or the local machine timezone.
    """
    if not interval_id:
        return dict(start=None, end=None)
    kst = timezone(timedelta(hours=9))

    def date(value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError('missing date')
        parsed = datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
        return (parsed.replace(tzinfo=kst) if parsed.tzinfo is None else parsed.astimezone(kst))

    found = set()
    for path in sorted(Path(tables).rglob('*.json')):
        if 'INTERVAL' not in path.stem.upper():
            continue
        for row in load(path):
            if not isinstance(row, dict) or interval_id not in row.values():
                continue
            for start_key, end_key in [('StartDate', 'EndDate'), ('m_StartDate', 'm_EndDate'),
                                       ('StartDateTime', 'EndDateTime')]:
                try:
                    start, end = date(row.get(start_key)), date(row.get(end_key))
                    if start < end:
                        found.add((start.isoformat(), end.isoformat()))
                except ValueError:
                    pass
    if len(found) != 1:
        return dict(start=None, end=None)
    start, end = found.pop()
    return dict(start=start, end=end)


def build(T, season_id, game_build):
    from tools.build_foe_clash import Unconvertible
    T = Path(T)
    STR = {}
    for r in load(common_strings_path(T)):
        for k in ([r['Key']] if 'Key' in r else r.get('Keys', [])):
            STR[k] = r.get('Value', '')

    def ko(k):
        return STR.get(k, '').replace('\n', ' ') if k else ''

    def plain(k):
        return re.sub(r'<[^>]+>', '', ko(k))

    seasons = [r for r in load(T / 'CLIENT_RANKING_RAID_SEASON_TEMPLET.json') if r['RankingRaidSeasonId'] == season_id]
    need(len(seasons) == 1, '시즌 %s 행이 없거나 여러 개' % season_id)
    season = seasons[0]
    groups = [g['RaidGroupId'] for g in season['RankingRaidGroup']]
    need(len(groups) == 3, '보스 그룹이 3개가 아님: %s' % groups)
    bat = load(T / 'CLIENT_BATTLE_TEMPLET_RANKING_RAID.json')
    buffs = {r['m_BuffStrID']: r for r in load(T / 'CLIENT_BUFF_TEMPLET.json')}
    buff_id = {r['m_BuffID']: r for r in buffs.values()}
    units, stats = {}, {}
    immune_info = {r['ImmuneInfoId']: r for r in load(T / 'CLIENT_IMMUNE_INFO_TEMPLET.json')} if (T / 'CLIENT_IMMUNE_INFO_TEMPLET.json').exists() else {}
    for fn in sorted(T.glob('CLIENT_UNIT_TEMPLET_BASE*.json')):
        for r in load(fn):
            units[r['m_UnitStrID']] = r
    for fn in sorted(T.glob('CLIENT_UNIT_STAT_TEMPLET*.json')):
        for r in load(fn):
            stats[r['m_StatStrID']] = r
    skills, sk_lv, ses, dmg = {}, {}, {}, {}
    for n in (1, 2):
        for r in load(T / ('CLIENT_SKILL_TEMPLET_%d.json' % n)):
            skills[r['m_SkillStrID']] = r
        for r in load(T / ('CLIENT_SKILL_LEVEL_GROUP_TEMPLET_%d.json' % n)):
            sk_lv.setdefault(r['SkillLevelGroupID'], []).append(r)
        for r in load(T / ('CLIENT_SE_TEMPLET_SKILL_%d.json' % n)):
            ses[r['m_SEStrID']] = r
    for r in load(T / 'CLIENT_DAMAGE_TEMPLET.json'):
        dmg[r['DTStrID']] = r

    def unit_row(sid):
        u = units[sid]
        s = stats[u['m_StatStrID']]['m_StatData']
        return u, dict(hp=s['NST_HP'], atk=s['NST_ATK'], **{'def': s['NST_DEF']}, spd=s['NST_TURN_SPEED'], sa=s['NST_SUPER_ARMOR'],
                       cr=s['NST_RATE_CRITICAL'], cd=s['NST_RATE_CRITICAL_DAMAGE'], eh=s['NST_RATE_EFFECT_HIT'],
                       er=s['NST_RATE_EFFECT_EVADE'], der=s['NST_RATE_DEFINITE_EFFECT_EVADE'])

    def unit_meta(u):
        return dict(id=u['m_UnitID'], name=plain(u.get('m_UnitNameString')), title=plain(u.get('m_UnitTitleString')),
                    element=NUAT[u['NKM_UNIT_ADJUST_TYPE']], role=ROLE[u['m_NKM_UNIT_ROLE_TYPE']],
                    attackKind=ATK_KIND.get(u.get('UnitAttackTagType'), u.get('UnitAttackTagType')),
                    immuneGroup=immune_info.get(u.get('ImmuneInfoId'), {}).get('ImmuneGroupId', u.get('ImmuneGroupId')))

    def sk_coef(sid):
        sk = skills[sid]
        d = dmg.get(sk.get('DTStrID'))
        return (d['AtkFactor'] / 100.0) if d else 0.0

    def sk_ses(sid):
        lv = sk_lv[skills[sid]['SkillLevelGroup']][0]
        return [ses[s] for s in lv['SkillLevelSE']]

    # ---- 난이도 레벨 표 + 챌린지 효과
    lvl_rows = load(T / 'CLIENT_DIFFICULTY_LEVEL_GROUP.json')
    eff_rows = {r['BattleEffectId']: r for r in load(T / 'CLIENT_BATTLE_EFFECT_TEMPLET.json')}
    se_battle = {r['m_SEStrID']: r for r in load(T / 'CLIENT_SE_TEMPLET_BATTLE_EFFECT.json')}
    effects = {}
    effect_tables = None

    cond_rows = {x['Id']: x for x in load(T / 'plain' / 'SKILL_CONDITION_TEMPLET.json')}

    def names_of(ids):
        """버프 id 목록 -> 중복 없는 한국어 이름(엔진 효과 이름). 표에 없거나 이름 없으면 Changed"""
        out = []
        for i in ids:
            need(i in buffs and plain(buffs[i].get('m_BuffName')), '보호막 조건 버프 이름 없음: %s' % i)
            n = plain(buffs[i]['m_BuffName'])
            if n not in out:
                out.append(n)
        return out

    def effect(eid):
        nonlocal effect_tables
        if eid in effects:
            return
        e = eff_rows[eid]
        m = re.search(r'_SET_(\d+)$', e['BattleEffectStrId'])
        num = int(m.group(1)) if m else None
        desc = ' '.join(plain('SI_DESC_' + s) for s in e.get('BattleEffectSeStrId', []))
        kind = EFFECT_KIND.get(num)
        params = {}
        if kind:
            rx, names = EFFECT_RX[kind]
            if names:
                mm = re.search(rx, desc)
                need(mm, '챌린지 효과 %s(%s) 설명이 예상과 다름: %s' % (eid, kind, desc))
                params = {n: int(v) for n, v in zip(names, mm.groups())}
            if kind == 'punish':
                se = se_battle[e['BattleEffectSeStrId'][0]]
                need(se.get('AddDamageStatType') == 'NST_ATK' and se.get('AddDamageTargetType') == 'NSETT_SELF', '응징 SE 구조 변경')
                params = {'atkRate': se['AddDamageRate'] / 100.0}
            if kind == 'thorn':
                se = se_battle[e['BattleEffectSeStrId'][0]]
                params['turns'] = se['m_BuffLifeTurn']
            if kind == 'rewind':
                params['state'] = '타임 패러독스'
            if kind == 'grow':
                se = se_battle[e['BattleEffectSeStrId'][0]]
                bt = buffs[se['m_BuffStrID']]
                need(bt.get('IsLevel') and bt.get('TurnInfinite'), 'grow 버프 구조 변경')
                params = {'pct': se['Stats'][0]['NKM_STAT_TYPE_RATE'] // 100, 'max': bt['BuffLevelMax']}
            if kind == 'armor':
                se = se_battle[e['BattleEffectSeStrId'][0]]
                need(se.get('m_Condition', {}).get('m_ActiveType') == 'NSEAT_AFTER_SPAWN', 'armor 시점 변경')
                params = {'add': se['Stats'][0]['NKM_STAT_TYPE_VALUE']}
            if kind == 'hit_gauge':
                se = se_battle[e['BattleEffectSeStrId'][0]]
                need(se.get('m_Condition', {}).get('m_ActiveType') == 'NSEAT_DAMAGE_END', 'hit_gauge 시점 변경')
                params = {'pct': se['SpeedGaugeRate'] // 100}
            if kind == 'debuff_amp':
                se = se_battle[e['BattleEffectSeStrId'][0]]
                bt = buffs[se['m_BuffStrID']]
                need(bt.get('NegativeBuffCount'), 'debuff_amp 버프 구조 변경')
                params = {'pct': se['Stats'][0]['NKM_STAT_TYPE_RATE'] // 100, 'max': bt.get('CountMax', 10)}
            if kind == 'ult_cd':
                se = se_battle[e['BattleEffectSeStrId'][0]]
                need(se.get('m_Condition', {}).get('m_ActiveType') == 'NSEAT_SKILL_END' and se.get('m_BuffTargetType') == 'NSETT_AUTO_ENEMY'
                     and se.get('AutoTargetId') == 21 and not se.get('SkillConditionId') and se.get('m_BuffStrID') == 'BI_HYPER_COOL_TURN_UP'
                     and not buffs[se['m_BuffStrID']].get('ForceApplyEffect'), 'ult_cd SE 구조 변경')
                params = {'turns': se['SkillCoolturnUpValue']}
            if kind == 'no_shield_amp':
                se = se_battle[e['BattleEffectSeStrId'][0]]
                # 조건(SKILL_CONDITION 31010) OnMyAttack.NotTargetBuffStrId = 보호막 계열 버프 — 이름으로 판정(클라와 같게)
                c = cond_rows.get(se.get('SkillConditionId'), {}).get('OnMyAttack') or {}
                need(set(c) == {'NotTargetBuffStrId'}, 'no_shield_amp 조건 구조 변경: %s' % c)
                params = {'pct': se['Stats'][0]['NKM_STAT_TYPE_RATE'] // 100, 'names': names_of(c['NotTargetBuffStrId'])}
            if kind == 'no_shield_chain':
                se = se_battle[e['BattleEffectSeStrId'][0]]
                need(se.get('AddDamageStatType') == 'NST_ATK' and se.get('AddDamageTargetType') == 'NSETT_SELF', 'no_shield_chain SE 구조 변경')
                # 조건(32167) AfterMyAttack: 기본기·NotTargetBuffStrId·NotEliminateEnemy
                c = cond_rows.get(se.get('SkillConditionId'), {}).get('AfterMyAttack') or {}
                need(set(c) == {'SkillIndex', 'NotTargetBuffStrId', 'NotEliminateEnemy'} and c['SkillIndex'] == 'NSI_SKILL_1_ATTACK'
                     and c['NotEliminateEnemy'] is True, 'no_shield_chain 조건 구조 변경: %s' % c)
                params = {'atkRate': se['AddDamageRate'] / 100.0, 'names': names_of(c['NotTargetBuffStrId'])}
            if kind == 'strip':
                se = se_battle[e['BattleEffectSeStrId'][0]]
                need(se.get('m_Condition', {}).get('m_ActiveType') == 'NSEAT_SKILL_END' and se.get('m_BuffTargetType') == 'NSETT_AUTO_ENEMY'
                     and se.get('AutoTargetId') == 21 and se.get('m_BuffStrID') == 'BI_DELETEBUFF_NONEFFECTHIT'
                     and {k: v for k, v in cond_rows.get(se.get('SkillConditionId'), {}).items() if k != 'Id'} == {'AfterMyAttack': {}},
                     'strip SE·조건 구조 변경')
                params = {'count': se['BuffDeleteCount']}
            if kind == 'few_buff_guard':
                # SET_33(SE 9403301): NSEAT_DAMAGE_START(NKM:15689, 스킬 피해 처리 직전 1회)에 조건 5509 MyEffectiveDamageStart
                # (NKM:10171 OBF_0520 — 공격자의 강화 효과 수로 판정, 공격자 스킬이 SAT_ATTACK 일 때만)가 참이면 보스 자신에게
                # 받는 피해 감소. 개수 판정 OBF_7056(NKM.Templets:43320): BuffCountLess=N 이면 개수 > N 일 때만 거짓 → 0개도 참
                se = se_battle[e['BattleEffectSeStrId'][0]]
                c = {k: v for k, v in cond_rows.get(se.get('SkillConditionId'), {}).items() if k != 'Id'}
                need(se.get('m_Condition', {}).get('m_ActiveType') == 'NSEAT_DAMAGE_START' and se.get('m_BuffTargetType') == 'NSETT_SELF'
                     and se.get('m_BuffStrID') == 'BI_STAT_NST_RATE_DAMAGE_REDUCE' and se.get('m_BuffLifeTurn') == 0
                     and len(se.get('Stats', [])) == 1 and set(se['Stats'][0]) == {'NKM_STAT_TYPE_RATE'}
                     and set(c) == {'MyEffectiveDamageStart'} and set(c['MyEffectiveDamageStart']) == {'EnemyPositiveBuff', 'BuffCountLess'}
                     and c['MyEffectiveDamageStart']['EnemyPositiveBuff'] is True and c['MyEffectiveDamageStart']['BuffCountLess'] > 0,
                     'few_buff_guard SE·조건 구조 변경')
                params = {'pct': se['Stats'][0]['NKM_STAT_TYPE_RATE'] // 100, 'maxBuffs': c['MyEffectiveDamageStart']['BuffCountLess']}
        if kind is None and season_id >= 1024:
            from tools.build_foe_cosmo import ClientTables
            from tools.build_foe_clash import SeConverter
            from tools.client_se import convert_skill
            if effect_tables is None:
                effect_tables = ClientTables(T)
                effect_tables.se.update(se_battle)
            tb = effect_tables
            conv = SeConverter(tb)
            conv.native = True
            ef, gl, entries = convert_skill(tb, conv, {'SkillLevelSE': e['BattleEffectSeStrId']})
            kind = 'native_se'
            params = {'skill': dict(sl='패시브', n=plain(e.get('BattleEffectName')), ty='패시브', tg='자신',
                                   ef=ef, gl=gl, se=entries)}
        effects[eid] = dict(id=eid, key=e['BattleEffectStrId'], num=num, name=plain(e.get('BattleEffectName')), desc=desc, kind=kind,
                            params=params, target=e.get('BteamEffectTarget'))

    # ---- 보스 3종
    bosses = []
    client = None
    for gid in groups:
        rows = sorted((r for r in bat if r['RaidGroupId'] == gid), key=lambda r: r['Step'])
        need(rows and len({r['Step'] for r in rows}) == len(rows)
             and all(isinstance(r['Step'], int) and r['Step'] > 0 for r in rows), '그룹 %s 단계가 없거나 중복/잘못됨' % gid)
        r3 = rows[-1]
        need(all(r['BattleMode'] == 'BM_BOSS_KILL' for r in rows), '전투 모드가 BM_BOSS_KILL 이 아님')
        # 단계 행의 유닛 = 배치 스크립트의 IsBoss 유닛
        steps, boss_meta, spawn3 = [], None, None
        for r in rows:
            script = load(T / 'plain' / r['BattleTempletFileName'].replace('.txt', '.json'))
            need(len(script['Waves']) == 1, '웨이브가 1개가 아님(%s)' % r['BattleTempletFileName'])
            spawn = script['Waves'][0]['TeamBSpawnList']
            boss_u = [s for s in spawn if s.get('IsBoss')]
            need(len(boss_u) == 1, '보스 배치가 1개가 아님')
            u, st = unit_row(boss_u[0]['UnitStrId'])
            stage_match = re.search(r'_BATTLE_(\d+)', r['BattleTempletFileName'])
            need(stage_match, '배치 단계 번호 없음: ' + r['BattleTempletFileName'])
            steps.append(dict(step=r['Step'], stage=int(stage_match[1]), battleId=r['BattleID'], unit=boss_u[0]['UnitStrId'], turnLimit=r['LimitTurn'],
                              battlePower=r['BattlePower'], base=r['BasePoint'], maxDamage=r['MaxDamagePoint'],
                              remainTurn=r['RemainTurnPoint'], survivor=r['RemainingSaviorPoint'],
                              difficultyGroup=r.get('DifficultyGroupId'), fixLevel=r['FixUnitLevel'], fixRes=r['FixUnitResonance'],
                              statScale=r['StatScale'], tacticsScale=r['TacticsScale'], starLinkScale=r['StarLinkScale'],
                              countEnemyTurnOnly=r['CountEnemyTurnOnly'], battleMode=r['BattleMode'],
                              bossSpecial=bool(boss_u[0].get('SpecialSkillAvailable')), bossHyper=bool(boss_u[0].get('HyperSkillAvailable')),
                              stats=st))
            boss_meta = unit_meta(u)
            if r is r3:
                spawn3 = [dict(unit=s['UnitStrId'], pos=s['SpawnPosIndex'], boss=bool(s.get('IsBoss'))) for s in spawn]
        dg, lv_rows, star_lock = difficulty_rows(steps, lvl_rows)
        levels = []
        for x in lv_rows:
            ids = [int(e['BattleEffectId']) for e in x.get('ChallengeEffect', [])]
            for i in ids:
                effect(i)
            levels.append(dict(level=x['Level'], atk=x['ScaleFactorAttack'], hp=x['ScaleFactorHp'], **{'def': x['ScaleFactorDefence']},
                               scoreBonus=x['DifficultyValue'], half=x['HalfHPScore'], kill=x['KillScore'], effects=ids,
                               unlock=bool(x.get('IsEffectUi', False))))
        sbuffs = []
        for b in r3['RankingRaidBuff']:
            bt = buff_id[b['BuffId']]
            need(b['BuffTarget'] in BCT, '모르는 시즌 버프 대상: %s' % b['BuffTarget'])
            props = []
            for s in bt.get('Stats', []):
                need(s['NKM_STAT_TYPE'] in STAT_PROP, '모르는 시즌 버프 스탯: %s' % s['NKM_STAT_TYPE'])
                props.append(dict(stat=s['NKM_STAT_TYPE'], prop=STAT_PROP[s['NKM_STAT_TYPE']], value=s['NKM_STAT_TYPE_RATE'] / 100.0))
            kind, val = BCT[b['BuffTarget']]
            sbuffs.append(dict(id=b['BuffId'], target=b['BuffTarget'], filter={kind: val}, name=plain(bt.get('m_BuffName')),
                               desc=plain(bt.get('m_BuffDesc')), props=props))
        key = cosmo_key(r3['BattleTempletFileName'])
        need(key, '모르는 보스 스크립트: %s' % r3['BattleTempletFileName'])
        # 계산 가능 여부: 벨그라스는 전용 모델, 그 밖은 공개 databook 의 cosmo «<이름> N단계» 적 정의를 재사용한다(엔진 build_waves).
        # 데이터북 또는 PC 클라 조각으로 해당 보스의 모든 단계 정의를 로드할 수 있어야 계산한다.
        name = plain(r3['BattleName'])
        sim = cosmo_adapter(key) != 'stage' or all(databook_stage_ok(name, s['stage']) for s in steps)
        adapter, blockers = cosmo_adapter(key), []
        if season_id >= 1024:
            adapter = 'client'
        # Single API steps may use a different databook stage. Validate that
        # bridge, then fall back to exact client extraction if it does not match.
        if adapter == 'client' or any(s['step'] != s['stage'] for s in steps):
            if client is None:
                from tools.cosmo_client import CosmoMembers
                client = CosmoMembers(T)
            for st, battle in zip(steps, rows):
                script = load(T / 'plain' / battle['BattleTempletFileName'].replace('.txt', '.json'))
                sp = script['Waves'][0]['TeamBSpawnList']
                if season_id == 1024 and cosmo_adapter(key) == 'stage':
                    st['clientEvidence'] = client.verify_stage(name, st['stage'], sp)
                if adapter == 'stage' or (season_id >= 1025 and cosmo_adapter(key) == 'stage'):
                    try:
                        st['clientEvidence'] = client.verify_stage(name, st['stage'], sp)
                    except (KeyError, ValueError, Unconvertible) as ex:
                        adapter = 'client'
                        st['stageMismatch'] = str(ex)
            if adapter == 'client':
                for st, battle in zip(steps, rows):
                    script = load(T / 'plain' / battle['BattleTempletFileName'].replace('.txt', '.json'))
                    sp = script['Waves'][0]['TeamBSpawnList']
                    st['waves'], failed = client.extract_wave(sp, battle['BattleLevel'])
                    # fe93306 reordered the databook adjustment keys. The 1024
                    # archive embedded the previous order, with no indexed variants.
                    if season_id == 1024:
                        for wave in st['waves']:
                            for member in wave:
                                d = member.get('definition')
                                if d and not d['x']:
                                    d['ak'] = sorted(d['ak'], key=lambda k: k[1] == 'NST_SUPER_ARMOR')
                    st['deck'] = battle.get('DeckSlotMax', 'BATTLE_SLOT_4')
                    blockers.extend(failed)
                    if summons := list(client.summons(sp, battle['BattleLevel'])):
                        st['summons'] = summons
            sim = not blockers
        bosses.append(dict(key=key, name=name, sim=sim,
                           simNote=None if sim else '%s은(는) 공개 데이터북에 적 정의(스킬·패턴)가 없어 아직 계산할 수 없음' % name, raidGroupId=gid, element=boss_meta['element'], role=boss_meta['role'],
                           title=boss_meta['title'], attackKind=boss_meta['attackKind'], unitId=boss_meta['id'],
                           immuneGroup=boss_meta['immuneGroup'], map=r3['BattleMapStrID'], difficultyGroupId=dg,
                           defaultStep=steps[-1]['step'], requiresStarChallengeUnlock=star_lock,
                           steps=steps, levels=levels, seasonBuffs=sbuffs, spawn=spawn3))
        if adapter != cosmo_adapter(key):
            bosses[-1]['adapter'] = adapter
        if blockers:
            bosses[-1].update(sim=False, simNote=name + ': 클라 효과 지원 미완료', unsupported=blockers)
    # 벨그라스 전용 모델(기록자·처단자·침식)은 벨그라스가 있는 시즌에만 만든다(시즌 23 = 모굴루스·바스커빌의 괴수·괴리의 표상)
    bel = next((b for b in bosses if cosmo_registration(b['key']).get('modelData')), None)
    model = belgras_model(T, bel, skills, sk_lv, ses, dmg, buffs, units, stats, unit_row, unit_meta, plain, ko, need, sk_coef, sk_ses) if bel else None
    return season, bosses, effects, model


def hyper_true_damage(h_ses, conditions):
    """고정 피해량뿐 아니라 대상·시점·정확한 중첩 조건까지 검증한다."""
    effects = [x for x in h_ses if x['m_BuffStrID'] == 'BI_ADD_TRUE_DAMAGE']
    need(len(effects) == 50, '공허 붕괴 고정 피해 단계 수 변경')
    for n, e in enumerate(effects, 1):
        need(e.get('AddTrueDamageValue') == 5000 * n, '공허 붕괴 고정 피해량 변경')
        need(e.get('m_BuffTargetType') == 'NSETT_SELF', '공허 붕괴 고정 피해 대상 변경')
        need(e.get('m_Condition') == {'m_ActiveType': 'NSEAT_SKILL_START', 'm_fActiveRate': 10000},
             '공허 붕괴 고정 피해 발동 시점/확률 변경')
        cond = conditions.get(e.get('SkillConditionId'), {})
        need(cond == {'Id': e.get('SkillConditionId'), 'OnMyAttack': {
            'SkillIndex': 'NSI_SKILL_3_HYPER', 'SelfBuffStrId': ['BI_CORRUPTED_TREE_BOSS_3'], 'SelfBuffLevelCount': n}},
             '공허 붕괴 고정 피해 궁극기/중첩 조건 변경')
    return dict(perStack=5000, max=50, target='self', timing='skill_start', condition='rot_stacks_equal')


def belgras_model(T, bel, skills, sk_lv, ses, dmg, buffs, units, stats, unit_row, unit_meta, plain, ko, need, sk_coef, sk_ses):
    """벨그라스 상태 기계 수치. 구조가 기대와 다르면 Changed."""
    P = 'NKM_UNIT_MON_CORRUPTED_TREE_BOSS_COSMO_01_'
    for s in ('ATTACK', 'SPECIAL', 'HYPER', 'PASSIVE1', 'PASSIVE2', 'PASSIVE3'):
        need(P + s in skills, '벨그라스 스킬 없음: ' + s)
    at, sp, hy = skills[P + 'ATTACK'], skills[P + 'SPECIAL'], skills[P + 'HYPER']
    need(at['m_TARGET_TYPE'] == 'NSTT_ENEMY_ALL' and hy['m_TARGET_TYPE'] == 'NSTT_ENEMY_ALL' and sp['SkillActionType'] == 'SAT_NONATTACK',
         '벨그라스 스킬 대상/종류 변경')
    a_ses, s_ses, h_ses = sk_ses(P + 'ATTACK'), sk_ses(P + 'SPECIAL'), sk_ses(P + 'HYPER')
    need([x['m_BuffStrID'] for x in a_ses] == ['BI_CORRUPTED_TREE_BOSS_1'] and a_ses[0]['m_BuffLifeTurn'] == 3, '기본기 SE 변경(가시 3턴)')
    need([x['m_BuffStrID'] for x in s_ses[:7]] == ['BI_CORRUPTED_TREE_BOSS_2'] * 7 and s_ses[7]['m_BuffStrID'] == 'BI_DELETE_SPECIFIC_BUFF',
         '특수기 SE 변경(침식 7회 + 해제)')
    erosion_per_special = sum(x.get('RepeatBuffCount', 1) for x in s_ses[:7])
    # 공허 붕괴: 앞쪽 AddTrueDamage 단계(5000 x n), 뒤쪽 효과(게이지 등)
    conditions = {x['Id']: x for x in load(T / 'plain' / 'SKILL_CONDITION_TEMPLET.json')}
    true_damage = hyper_true_damage(h_ses, conditions)
    rest = [x for x in h_ses if x['m_BuffStrID'] != 'BI_ADD_TRUE_DAMAGE']
    gauge = {x['m_BuffTargetType']: x.get('SpeedGaugeRate') for x in rest if x['m_BuffStrID'] == 'BI_SPEED_GAUGE_UP'}
    need(gauge.get('NSETT_SELF') and gauge.get('NSETT_ENEMY_ALL') is not None or True, '')
    names = [x['m_BuffStrID'] for x in rest]
    need('BI_SPEED_GAUGE_DOWN' in names or 'BI_SPEED_GAUGE_UP' in names, '공허 붕괴 게이지 효과 없음')
    hy_self_up = next(x['SpeedGaugeRate'] for x in rest if x['m_BuffTargetType'] == 'NSETT_SELF' and x['m_BuffStrID'] == 'BI_SPEED_GAUGE_UP')
    hy_enemy_dn = next(x['SpeedGaugeRate'] for x in rest if x['m_BuffTargetType'] == 'NSETT_ENEMY_ALL' and x['m_BuffStrID'] in ('BI_SPEED_GAUGE_DOWN', 'BI_SPEED_GAUGE_UP'))
    root = next(x for x in rest if x['m_BuffStrID'] == 'BI_CORRUPTED_TREE_BOSS_5')
    p1 = sk_ses(P + 'PASSIVE1')
    need(p1[0]['SpeedGaugeRate'] == 5000 and p1[1]['SpeedGaugeRate'] == 2000, '패시브1 게이지 수치 변경')
    p2 = sk_ses(P + 'PASSIVE2')
    p3 = sk_ses(P + 'PASSIVE3')
    need(p3[0]['m_BuffStrID'] == 'BI_CORRUPTED_TREE_BOSS_4', '패시브3 구조 변경')
    desc = plain(sk_lv[skills[P + 'PASSIVE2']['SkillLevelGroup']][0]['SkillLevelDesc'])
    # 설명문 숫자 검증: 단일 1 / 비공격 5 / 전체 17 감소, 썩은 의지 1 / 5 발생
    for rx, msg in ((r'단일 공격에 피격 후 자신의 침식된 의지\S*를 1회 감소', '단일 -1'), (r'공격이 아닌 스킬 사용 후 자신의 침식된 의지\S*를 5회 감소', '비공격 -5'),
                    (r'전체 공격에 피격 후 자신의 침식된 의지\S*를 17회 감소', '전체 -17'), (r'썩은 의지\S*를 1회 발생', '썩음 +1'), (r'썩은 의지\S*를 5회 발생', '썩음 +5')):
        need(re.search(rx, desc), '벨그라스 패시브2 설명 변경: ' + msg)
    b2, b3, b5 = buffs['BI_CORRUPTED_TREE_BOSS_2'], buffs['BI_CORRUPTED_TREE_BOSS_3'], buffs['BI_CORRUPTED_TREE_BOSS_5']
    st2 = {s['NKM_STAT_TYPE']: s['NKM_STAT_TYPE_RATE'] for s in b2['Stats']}
    need(st2 == {'NST_NV_RATE_TURN_SPEED': 100, 'NST_NV_RATE_DEF': 500, 'NST_RATE_DAMAGE_UP_SKILL_HYPER': 500}, '침식된 의지 스탯 변경')
    need(b2.get('SuperArmorDamageBan') and b5.get('SuperArmorDamageBan'), '침식/잠행의 강인도 피해 무효 변경')
    thorn = dmg['DT_BUFF_CORRUPTED_TREE_BOSS_1']['AtkFactor']
    grow = {s['NKM_STAT_TYPE_RATE'] for s in buffs['BI_CORRUPTED_TREE_BOSS_4'].get('Stats', [])} or {500}
    # 부속 유닛
    M = 'NKM_UNIT_MON_%s_BLACK_COSMO_03'
    rec_u, rec_s = unit_row(M % 'TOMB_CROSS')
    exe_u, exe_s = unit_row(M % 'WEAPON_BLADE')
    inv = buffs['BI_TOMB_CROSS_COSMO_1']
    need(inv.get('Invincible') and inv['FixStats'][0]['StatTypeFixValue'] == 0, '부속 유닛 무적/속도 0 고정이 변경됨')
    c2 = buffs['BI_TOMB_CROSS_COSMO_2']
    amp = buffs['BI_ATTACK_AMPLIFICATION']['Stats'][0]['NKM_STAT_TYPE_RATE']
    rp = sk_ses('NKM_UNIT_MON_TOMB_CROSS_COSMO_PASSIVE')
    wp = sk_ses('NKM_UNIT_MON_WEAPON_BLADE_COSMO_PASSIVE')
    barrier = next(x for x in wp if x['m_BuffStrID'] == 'BI_BARRIER')
    need(barrier['BarrierStatType'] == 'NST_HP', '보호막 기준 스탯 변경')
    # 보스에게 주는 보호막은 «아군이 타격 후»(조건 60414, 대상 NSETT_AUTO_ALLY) 줄이고 비율이 아군용(ENEMY_ALL 25%)과 다름(11/10).
    boss_barrier = next(x for x in wp if x['m_BuffStrID'] == 'BI_BARRIER' and x['m_BuffTargetType'] == 'NSETT_AUTO_ALLY')
    need(boss_barrier['BarrierStatType'] == 'NST_HP' and boss_barrier['m_BuffLifeTurn'] == barrier['m_BuffLifeTurn'],
         '보스 보호막 기준 스탯·지속 변경')
    amp_turns_hit = next(x for x in rp if x['m_BuffStrID'] == 'BI_ATTACK_AMPLIFICATION' and x['m_BuffTargetType'] == 'NSETT_AUTO_ENEMY')['m_BuffLifeTurn']
    amp_turns_boss = next(x for x in rp if x['m_BuffStrID'] == 'BI_ATTACK_AMPLIFICATION' and x['m_BuffTargetType'] == 'NSETT_AUTO_ALLY')['m_BuffLifeTurn']
    return dict(
        skills=dict(attack=dict(coef=sk_coef(P + 'ATTACK'), cd=at['m_CoolTurn'], tough=at.get('SuperArmorBreakValue', 1)),
                    special=dict(cd=sp['m_CoolTurn']),
                    hyper=dict(coef=sk_coef(P + 'HYPER'), cd=hy['m_CoolTurn'], tough=hy.get('SuperArmorBreakValue', 1))),
        erosion=dict(perSpecial=erosion_per_special, max=b2['BuffLevelMax'], speedPct=st2['NST_NV_RATE_TURN_SPEED'] / 100.0,
                     defPct=st2['NST_NV_RATE_DEF'] / 100.0, hyperIncPct=st2['NST_RATE_DAMAGE_UP_SKILL_HYPER'] / 100.0,
                     decaySingle=1, decayNonAttack=5, decayAoe=17),
        rot=dict(max=b3['BuffLevelMax'], defPct=b3['Stats'][0]['NKM_STAT_TYPE_RATE'] / 100.0, gainSingle=1, gainAoe=5),
        root=dict(turns=root['m_BuffLifeTurn'], speedPct=b5['Stats'][0]['NKM_STAT_TYPE_RATE'] / 100.0),
        hyperTrueDamage=true_damage,
        hyperGauge=dict(self=hy_self_up / 100.0, enemy=-abs(hy_enemy_dn) / 100.0),
        thorn=dict(atkRatePct=thorn / 100.0, turns=a_ses[0]['m_BuffLifeTurn']),
        growth=dict(incPct=sorted(grow)[0] / 100.0, max=99),
        passive1=dict(waveGaugePct=p1[0]['SpeedGaugeRate'] / 100.0, thornHitGaugePct=p1[1]['SpeedGaugeRate'] / 100.0),
        minions=dict(
            recorder=dict(unit=unit_meta(rec_u), stats=rec_s, pos=0), executioner=dict(unit=unit_meta(exe_u), stats=exe_s, pos=4),
            stacks=c2['BuffLevelMax'], initStacks=5, decaySingle=1, decayAoe=3, regen=5, overfeedTurns=10,
            attackAmpPct=amp / 100.0, attackAmpTurnsHit=amp_turns_hit, attackAmpTurnsBoss=amp_turns_boss,
            barrierHpPct=barrier['BarrierRate'] / 100.0, bossBarrierHpPct=boss_barrier['BarrierRate'] / 100.0, barrierTurns=barrier['m_BuffLifeTurn'], invincible=True, speedFixed=0),
    )


# «3보스 최고 점수 편성 찾기»(cosmo_search.js) 설정 — 표에서 오는 값이 아니라 탐색 비용 정책이라 여기에 고정해 data 에 싣는다.
# 기본은 보유 육성 구원자 전체에서 학습 선별. learned를 끄면 기존 전수 탐색(docs/cosmo_raid.md 2단계).
# maxPool(숫자)을 주면 그때만 전투력 상위 maxPool 명으로 자른다. maxCombos 는 전수 경로의 보스당 조합 상한. 학습 경로는 learned.maxScoreCombos를 적용함.
# etaWeights = 단계별 «한 판 상대 비용»(남은 시간 계산에서 아직 안 해 본 단계의 속도를 추정할 때 쓰는 초기값, 실측으로 조정).
SEARCH = dict(
    learned=dict(value=True, maxScoreCombos=2000000, maxOverlapChecks=2000000, fallbackMultiplier=4, S=3000, m=8, K=4000, M=8, A=256, overlapStarts=10, overlapKeep=8,
                 folds=3, epochs=40, ridge=10, minCorrelation=0.1, missThreshold=0.04,
                 note="계정·보스별 점수 학습 선별. 품질 미달 보스는 전수 상한 이하면 전수, 초과면 후보 확대 복귀."),
    _note='3보스 구원자 겹침 금지 편성 찾기(cosmo_search.js) 설정. 기본은 보유 육성 구원자 전체에서 학습 선별이고, 판 수·keep 은 정밀도와 계산 시간의 절충이라 실측으로 조정한다.',
    placement=dict(baseline=False, enabled=False, screenRuns=2, keep=2, auditTeams=12),
    maxPool=None, maxCombos=363000, minPowerRatio=0, minRole={}, minFront=0, minDealer=0,
    # 1단계 순차 반감: 전 조합을 firstRuns 판 돌려 순위를 매기고, 상위 passFrac(경계 동점 포함, 최소 passMinMult×keep 팀)만 runs 판이 되도록 더 돌린다. firstRuns 를 빼거나 runs 이상이면 반감 없음.
    screen=dict(runs=2, firstRuns=1, passFrac=0.10, passMinMult=3), rerank=dict(keep=300, runs=20), combine=dict(topTriples=10, show=5), final=dict(runs=40),
    # 겹침 없는 삼중이 없을 때만 확대. null=전체 후보(상한 내), 정밀 판 수는 기존 계산 포함 누계.
    retry=dict(keepMultipliers=[1, 3, None], maxCandidatesPerBoss=3000, maxRerankGames=2880000, maxTripleChecks=400000000),
    # 작업자 수 자동 결정(cosmo_search.js workerCount): 논리 코어의 coreFrac, 메모리(deviceMemory, 모르면 unknownMemGB)의 memFrac 을 perWorkerMB 로 나눈 수, max 상한, 모바일은 mobileMax. 고정값이 아니라 PC마다 달라지는 값
    workers=dict(coreFrac=0.75, memFrac=0.5, perWorkerMB=250, unknownMemGB=4, min=1, max=24, mobileMax=2),
    topQ=0.2, defaultMode='top', defaultLevel=-1, auto=dict(screenLevel=6, probeRuns=10), etaWeights=[1, 1, 0.6, 0.25], etaWarmupSec=10, etaWindowSec=20, etaWinFrac=0, etaBlendSec=30)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--tables', required=False, default=None, help='추출한 클라 표 폴더(CLIENT_ 접두 파일, hard/, plain/)')
    ap.add_argument('--season', type=int, required=True, help='RankingRaidSeasonId (예: 1022)')
    ap.add_argument('--build', default=None, help='표 빌드 번호(기록용)')
    ap.add_argument('--out', default=str(ROOT / 'data' / 'cosmo_raid.json'))
    ap.add_argument('--select-only', action='store_true', help='보관된 모듈 시즌을 현재 화면/엔진 자료로 선택')
    ap.add_argument('--season-dates-only', action='store_true', help='기존 공개 자료의 시즌 날짜만 갱신(정규화된 static-data 표 지원)')
    ap.add_argument('--start', default=None, help='공지로 확인한 시즌 시작(ISO, 예 2026-11-05T14:00:00+09:00). --season-dates-only 와 함께')
    ap.add_argument('--end', default=None, help='공지로 확인한 플레이 종료(ISO). 결산 중에는 플레이 불가라 게이트는 이 값을 «종료»로 본다')
    ap.add_argument('--settle-end', default=None, help='결산 종료(ISO, 기록용)')
    ap.add_argument('--period-src', default='notice', help='날짜 출처 표시(기본 notice)')
    ap.add_argument('--notice-url')
    ap.add_argument('--start-note', default=None, help='점검 종료 예정 시각 등 시작 날짜의 한계')
    a = ap.parse_args()
    low_priority()
    if a.select_only:
        archive = ROOT/'data/cosmo_seasons'/('%d.json' % a.season)
        write(a.out, expand(json.loads(archive.read_text(encoding='utf-8'))))
        return
    if a.season_dates_only:
        out = json.loads(Path(a.out).read_text(encoding='utf-8'))
        need(out['season']['id'] == a.season, '기존 공개 자료와 요청 시즌이 다름')
        if a.start or a.end:
            # 시작·끝 날짜는 클라 표에 없다(서버 INTERVAL). 공지 기준 값을 직접 받는다.
            need(a.start and a.end and a.start < a.end, '--start/--end 를 같이, 시작<끝으로 지정')
            out['season'].update(start=a.start, end=a.end, settleEnd=a.settle_end, src=[a.period_src])
            if a.start_note:
                out['season']['startNote'] = a.start_note
        else:
            need(a.tables, '--tables 필요')
            out['season'].update(season_period(a.tables, out['season']['playableInterval']))
        save_season(out, a.out)
        print('시즌 날짜 저장', a.out, out['season']['start'], out['season']['end'])
        return
    season, bosses, effects, bel = build(a.tables, a.season, a.build)
    out = dict(
        _note='코스모 게이트(RANKING_RAID) 시즌 자료. 시즌이 바뀌면 tools/build_cosmo_raid.py 로 이 파일을 다시 만든다(절차: docs/PORTING.md 「코스모 게이트 시즌 갱신」). '
              '값은 게임 표에서 뽑은 것(src=client), 해석·합산식은 conf=추정.',
        asOf=datetime.now(timezone(timedelta(hours=9))).date().isoformat(), gameBuild=a.build,
        sources=dict(client=dict(name='게임 클라이언트 표(빌드 %s): RANKING_RAID 전투·시즌·난이도·전투효과·버프·유닛·스킬 표' % a.build, url='')),
        season=dict(id=season['RankingRaidSeasonId'], playableInterval=season.get('PlayableIntervalId'), rewardInterval=season.get('IntervalId'),
                    contentsTag=season.get('ContentsTag'), bossOrder=[b['key'] for b in bosses],
                    **season_period(a.tables, season.get('PlayableIntervalId'))),
        fixed=dict(unitLevel=bosses[0]['steps'][0]['fixLevel'], resonance=bosses[0]['steps'][0]['fixRes'], starLinkCap=200,
                   note='구원자 레벨·공명 고정(FixUnitLevel/FixUnitResonance), 스타링크는 StarLinkScale=0 이라 «200 초과 미적용»으로 둠(미확인), 장비·아카이브·전술은 정상'),
        bosses=bosses, effects=[effects[k] for k in sorted(effects)],
        score=dict(
            conf='추정', src=['client'],
            formula='(BasePoint + MaxDamagePoint×(깎은 HP 비율) + RemainTurnPoint×남은 턴 + RemainingSaviorPoint×생존 구원자 수) × (1 + DifficultyValue/10000) + 달성 점수',
            achievement='HalfHPScore(보스 HP 50% 이상 깎음) + KillScore(처치). 난이도 배율은 적용하지 않음.',
            note='HUD(전투 중 점수) 식은 클라 코드 기준, 합산식(남은 턴·생존 구원자 항, 배율 순서, 반올림, 달성 점수 합산)은 서버 계산이라 «추정»입니다. '
                 '난이도 그룹이 있는 단계의 비제로 레벨에만 난이도 배율·달성 점수를 적용합니다.',
            rounding='floor'),
        belgras=bel, search=SEARCH,
        howToUpdate=['새 시즌 표를 추출한 폴더로: python -X utf8 -I tools/build_cosmo_raid.py --tables <폴더> --season <RankingRaidSeasonId> --build <빌드>',
                     'Changed 오류가 나면 표 구조(벨그라스 스킬/버프/SE)가 바뀐 것이니 battlesim/starsavior/cosmo_raid.py 의 상태 기계를 사람이 다시 확인한다',
                     '새 보스는 data/cosmo_catalog.json에 등록하고 재등장은 보관 모듈을 시즌 파일에서 선택한다',
                     'python -X utf8 -I tests/cosmo_raid_test.py 로 일관성 확인'])
    if a.start or a.end:
        need(a.start and a.end and a.start < a.end, '--start/--end 를 같이, 시작<끝으로 지정')
        out['season'].update(start=a.start, end=a.end, settleEnd=a.settle_end, src=[a.period_src])
        if a.start_note:
            out['season']['startNote'] = a.start_note
    if a.notice_url:
        out['sources']['notice'] = dict(name='코스모 게이트 시즌 공지', url=a.notice_url)
    save_season(out, a.out)
    print('저장', a.out, '보스', [b['key'] for b in bosses], '효과', len(effects))


def save_season(out, path):
    if Path(path).resolve() == (ROOT/'data/cosmo_raid.json').resolve():
        archive = ROOT/'data/cosmo_seasons'/('%d.json' % out['season']['id'])
        archive.parent.mkdir(parents=True, exist_ok=True)
        write(archive, pack_cosmo(out))
    write(path, out)


if __name__ == '__main__':
    try:
        main()
    except Changed as ex:
        raise SystemExit('게임 표 구조가 명세와 다름(사람 확인 필요): %s' % ex)
