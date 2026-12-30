"""Shared client monster extraction for season adapters (no guild configuration)."""
import hashlib
import json
from tools.build_foe_clash import (ROLE, ELEM, ATTACK_KIND, spawn_flag,
    SkillBuilder, SeConverter, Unconvertible, db_shapes, SKILL_TY, TARGET_TG, clean_markup)
from battlesim.starsavior.foe import foe_stats, SK_NST


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':')).encode()).hexdigest()


class ClientMembers:
    def member(self, sp, level):
        tb, raw = self.tb, self.raw
        u = tb.units[sp['UnitStrId']]
        st = tb.stat[u['m_StatStrID']]
        growth = tb.per_level[st['m_StatAddPerLevelStrID']]
        names = [tb.ko(tb.skill[sid]['m_SkillName']) for sid in u['m_listSkill']]
        candidates = [i for i, d in enumerate(raw['u']) if d['n'] == tb.ko(u['m_UnitNameString'])
                      and d['r'] == ROLE[u['m_NKM_UNIT_ROLE_TYPE']]
                      and [raw['s'][si]['n'] for si in d['sk'][:len(names)]] == names]
        # 데이터북은 교체 스킬을 기본 6개 뒤에 붙인다. 추가 이름도 클라 교체 SE의 연결에서 확인한다.
        if any(len(raw['u'][i]['sk']) > len(names) for i in candidates):
            tb.load_effects(self.static)
            reachable = set(u['m_listSkill'])
            pending = list(reachable)
            while pending:
                sid = pending.pop()
                for lv in tb.level[tb.skill[sid]['SkillLevelGroup']]:
                    for seid in lv.get('SkillLevelSE', []):
                        target = tb.se[seid].get('AfterChangeSkillStrId')
                        if target and target not in reachable:
                            reachable.add(target)
                            pending.append(target)
            allowed_names = {tb.ko(tb.skill[sid]['m_SkillName']) for sid in reachable}
            candidates = [i for i in candidates if all(raw['s'][si]['n'] in allowed_names for si in raw['u'][i]['sk'])]
        # 같은 스킬 이름의 다른 변형을 조용히 선택하지 않는다.
        variants = {digest([raw['s'][si] for si in raw['u'][i]['sk']]) for i in candidates}
        if candidates and len(variants) != 1 and not getattr(self, 'native', False):
            raise ValueError('스킬 변형 구별 필요: ' + sp['UnitStrId'])
        ui = candidates[0] if candidates and not getattr(self, 'native', False) else None
        base = dict(b=[st['m_StatData'].get(k, 0) for k in SK_NST], gw=[growth.get(k, 0) for k in SK_NST[:3]])
        ak = {v[1]: i for i, v in enumerate(raw['ak'])}
        stats, lev = foe_stats(raw, base, {'a': [[ak[k], v] for k, v in sp.get('AddStatData', {}).items()]}, {'lv': level})
        # 기존 FoeDef 효과 해석을 재사용하되 수치·속성·칸·쿨은 클라 배치에서 직접 받는다.
        out = dict(unit=sp['UnitStrId'], foe=ui, skills=u['m_listSkill'],
                    stats=stats, level=lev, element=ELEM.get(sp.get('ChangeAdjustType'), ELEM[u['NKM_UNIT_ADJUST_TYPE']]),
                    role=ROLE[u['m_NKM_UNIT_ROLE_TYPE']], name=tb.ko(u['m_UnitNameString']),
                    boss=bool(sp.get('IsBoss')), elite=u['NKM_UNIT_GRADE']=='NUG_ELITE', slot=sp['SpawnPosIndex'], spawn=spawn_flag(sp),
                    hitStats={k:st['m_StatData'].get(k,0) for k in ('NST_RATE_HIT','NST_RATE_EVADE')},
                    source=self.source('UNIT_TEMPLET_BASE2', 'm_UnitStrID', sp['UnitStrId']))
        if ui is None:
            out['definition'] = self.definition(u, base)
        else:
            out['foeSignature'] = digest([raw['u'][ui]['n'], [raw['s'][si] for si in raw['u'][ui]['sk']]])
        # 시즌의 실제 UnitStrId로 자동 대상·강제 적용·추가 행동을 연결함.
        tb.load_effects(self.static)
        from tools.build_foe_auto import unit_rules
        definition = out.get('definition') or raw
        unit = definition['u'][0 if ui is None else ui]
        se = {}
        for sid in u['m_listSkill']:
            values = {tuple(r.get('SkillLevelSE',[])) for r in tb.level[tb.skill[sid]['SkillLevelGroup']]}
            if len(values) != 1: raise ValueError('길드 적 스킬 레벨별 효과가 다름: '+sid)
            se[sid] = [tb.se[n] for n in values.pop()]
        rules = unit_rules(unit,definition,u,tb.skill,tb.auto_skill,tb.auto_target,se,
                           {bid:tb.buff_name(bid) for bid in tb.buff})
        def line(k):
            si,li=map(int,k.split(':'));sk=definition['s'][si]
            return [sk['sl'],sk['ef'][li]]
        out['clientRules'] = dict(skills=rules['skills'],order=rules.get('order',[]),
            lines=[line(k)+[v] for k,v in rules['lines'].items()],
            enforceSelf=[line(k)+[v] for k,v in rules.get('enforce_self',{}).items()],
            force=[line(k) for k in rules.get('force',[])],
            se=[line(k)+[v] for k,v in rules.get('se',{}).items()])
        return out

    def react_rule(self, sid, sk):
        """NST_REACT 발동 규칙. 못 읽으면 거절한다(칸 이름만 남기면 전투에서 한 번도 발동하지 않음)."""
        from tools.build_foe_react import TARGET_TYPE, TIMING, translate_conds
        tb = self.tb
        row = {k: v for k, v in tb.cond.get(sk.get('ReactConditionID'), {}).items() if k != 'Id'}
        if len(row) != 1 or next(iter(row)) not in TIMING or sk['m_TARGET_TYPE'] not in TARGET_TYPE:
            raise Unconvertible('트리거 스킬 발동 조건 미지원: ' + sid)
        head, body = next(iter(row.items()))
        conds = translate_conds(body, {bid: tb.buff_name(bid) for bid in tb.buff})
        if conds is None:
            raise Unconvertible('트리거 스킬 발동 조건 미해석: ' + sid)
        return dict(timing=TIMING[head], conds=conds, target=TARGET_TYPE[sk['m_TARGET_TYPE']])

    def definition(self, u, base):
        tb = self.tb
        tb.load_effects(self.static)
        conv = SeConverter(tb)
        conv.native = getattr(self, 'native', False)
        sb = SkillBuilder(tb, conv, {} if conv.native else db_shapes(self.raw))
        skills = []
        for sid in u['m_listSkill']:
            sk = tb.skill[sid]
            if conv.native:
                lv = sb.level_row(sk)[0]
            else:
                ef, gl, _, lv = sb.ef_for(sid)
            native_se = []
            if conv.native:
                # Preserve every SE in table order, including repeated identical
                # grant/delete pairs. Text collapsing loses their interleaving.
                from tools.client_se import convert_skill
                ef, gl, native_se = convert_skill(tb, conv, lv)
            slot = next((v for k,v in [('ATTACK','기본기'), ('SPECIAL','특수기'), ('HYPER','궁극기')] if sid.endswith('_'+k)), '패시브')
            d = dict(id=sid, sl=slot, n=tb.ko(sk['m_SkillName']), ty=SKILL_TY[sk['m_NKM_SKILL_TYPE']],
                     tg={**TARGET_TG, 'NSTT_REACT_ENEMY_TARGET': '적 단일'}[sk['m_TARGET_TYPE']], cd=sk.get('m_CoolTurn'), ab=sk.get('SuperArmorBreakValue',0),
                     d1=clean_markup(tb.ko(lv.get('SkillLevelDesc'))), ef=ef, gl=gl)
            if conv.native:
                d['se'] = native_se
            dt = tb.dt.get(sk.get('DTStrID'), {})
            if dt.get('AtkFactor'):
                d['dm'] = '공격력×%g%%' % (dt['AtkFactor']/100)
            if sk['m_TARGET_TYPE'] == 'NSTT_ENEMY_ALL':
                d['all'] = 1
            if sk.get('AutoSkillId'):
                from tools.build_foe_auto import filters, conds
                names = {bid: tb.buff_name(bid) for bid in tb.buff}
                d['auto'] = dict(t='enemy_one', rows=[dict(c=conds(r.get('Condition',{}), names),
                                  f=filters(tb.auto_target[r['TargetConditionId']],names))
                                  for r in tb.auto_skill[sk['AutoSkillId']]['SkillConditions']])
            if conv.native and sk['m_NKM_SKILL_TYPE'] == 'NST_REACT':
                d['react'] = self.react_rule(sid, sk)
            skills.append(d)
        immune = []
        group = getattr(tb, 'immune_info', {}).get(u.get('ImmuneInfoId'), {}).get('ImmuneGroupId', u.get('ImmuneGroupId'))
        for r in tb.immune.get(group, []):
            for bid in r['ImmuneBuffIdList']:
                name = tb.ko(r.get('ImmuneBuffName')) or tb.buff_name(bid)
                if name and name not in [v['n'] for v in immune]:
                    immune.append(dict(n=name))
        unit = dict(base, n=tb.ko(u['m_UnitNameString']), r=ROLE[u['m_NKM_UNIT_ROLE_TYPE']],
                    el=ELEM[u['NKM_UNIT_ADJUST_TYPE']], g='보스' if u['NKM_UNIT_GRADE']=='NUG_BOSS' else '일반',
                    k={**ATTACK_KIND, 'UAT_VOID': '공허', 'UAT_ELEMENT': '원소', 'UAT_SPIRIT': '정신', 'UAT_PIERCE': '관통'}[u['UnitAttackTagType']], sk=list(range(len(skills))), im=immune)
        if conv.native:
            unit['native_se'] = True
        return dict(u=[unit], s=skills, x=[], ak=self.raw['ak'], unmodeled=[] if conv.native else sb.unmodeled)
