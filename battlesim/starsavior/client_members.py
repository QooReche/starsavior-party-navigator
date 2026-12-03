"""Build client monster waves without attaching a content-specific controller."""
import hashlib
import json
from .foe import FoeDef, load_foe


def client_member_waves(st, cfg, scale, namespace, src):
    raw = load_foe(src)
    waves = []
    for w in st['waves']:
        row = []
        for member in w:
            custom = member.get('definition')
            ui = member['foe']
            if custom is None:
                signature = hashlib.sha256(json.dumps([raw['u'][ui]['n'], [raw['s'][si] for si in raw['u'][ui]['sk']]],
                    ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
                if signature != member['foeSignature']:
                    raise ValueError('길드 적 자료가 바뀜: 시즌을 재추출해야 함 (' + member['unit'] + ')')
            else:
                # 독립 조각은 기존 foe:0 자동 대상 자료를 차용하지 않는다.
                # FoeDef가 붙인 표를 아래에서 조각 자체 메타로 대체한다.
                ui = 0
            s = member['stats']
            stats = dict(zip(('hp','atk','def','spd','cr','cd','eh','er','der','sa'),
                             (s[k] for k in ('hp','atk','def','spd','crit','critdmg','hit','evade','abs_evade','tough'))))
            if member['boss']:
                stats = scale(stats)
            d = FoeDef(custom or raw, ui, st={'lv':member['level']}, stats_override=stats,
                       key_override=namespace + ':' + member['unit'] if custom else None)
            if custom:
                d.auto = {s['sl']:s['auto'] for s in custom['s'] if s.get('auto')}
                d.auto_lines, d.force_lines, d.enforce_self, d.skill_order = {}, set(), {}, ()
                d.unmodeled.extend('길드 효과 미반영: %s — %s' % (u['se'],u['reason']) for u in custom['unmodeled'])
            if member.get('clientRules'):
                rules = member['clientRules']
                d.auto, d.skill_order = rules['skills'],rules['order']
                d.auto_lines = {(sl,text):spec for sl,text,spec in rules['lines']}
                d.enforce_self = {(sl,text):spec for sl,text,spec in rules['enforceSelf']}
                d.force_lines = {tuple(row) for row in rules['force']}
                d.se_meta = {(sl,text):target_type for sl,text,target_type in rules['se']}
            # Native metadata is paired directly with SE IDs; do not replace it
            # with the optional databook text matcher (repeated SEs are valid).
            for key, meta in d.client_se.items():
                if meta.get('auto'):
                    d.auto_lines[key] = meta['auto']
                if meta.get('force'):
                    d.force_lines.add(key)
                if meta.get('target'):
                    d.se_meta[key] = meta['target']
                if meta.get('enforce_self'):
                    d.enforce_self[key] = meta['enforce_self']
            d.name, d.role, d.element = member['name'], member['role'], member['element']
            if 'hitStats' in member:
                d.stats.update(hit=member['hitStats']['NST_RATE_HIT'], evade=member['hitStats']['NST_RATE_EVADE'])
            d.boss = member['boss']
            d.grade = '보스' if d.boss else ('정예' if member.get('elite') else '일반')
            d.spawn, d.slot = member['spawn'], member['slot']
            d.game_slot, d.game_deck = member['slot'], st.get('deck', 'BATTLE_SLOT_4')
            setattr(d, namespace, cfg)
            row.append(d)
        waves.append(row)
    return waves
