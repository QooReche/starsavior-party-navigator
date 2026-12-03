"""길드 시즌 정본과 보스 실행기. 날짜는 실행기 선택에 관여하지 않는다."""
import hashlib
import json
import os

from .. import datafile
from .data import SRC
from .boss_registry import expand, guild_waves, dependency_digest


@datafile.cached
def load(season_id=None, src=SRC):
    if season_id is None:
        season_id = datafile.load('guild_current', src)['seasonId']
    if isinstance(season_id, bool) or not str(season_id).isdigit():
        raise ValueError('길드 시즌 id는 양의 정수: %r' % season_id)
    try:
        g = expand(datafile.load('guild_seasons/%d' % int(season_id), src), src)
        check_dependencies(src, tuple(g.get('dependencies', {}).items()))
        return g
    except FileNotFoundError:
        raise ValueError('보관되지 않은 길드 시즌: %s' % season_id) from None


@datafile.cached
def check_dependencies(src, entries):
    for name, expected in entries:
        if dependency_digest(os.path.join(src, name)) != expected:
            raise ValueError('길드 실행 자료가 바뀜: 시즌 재추출 필요 ('+name+')')


def identity(options, src=SRC):
    g = load(options.get('seasonId'), src)
    version = options.get('dataVersion')
    if version and version != g['dataVersion']:
        raise ValueError('길드 시즌 자료 버전이 다름: 화면을 새로 고쳐야 함')
    return '%s:%s' % (g['season']['id'], g['dataVersion'])


def build_waves(options, src=SRC):
    identity(options, src)
    g = load(options.get('seasonId'), src)
    step = int(options.get('step', g['defaultStep']))
    return guild_waves(g, options, step, src)


def bfb_waves(g, options, step, src):
    from .guild_bfb import build_waves
    return build_waves(int(options.get('level', 0)), options.get('sets'), src,
                       options.get('support'), season=g)


def client_waves(g, options, step, src):
    from .foe import FoeDef, load_foe
    from .guild_common import config, scale_stats
    st = next((s for s in g['steps'] if s['step'] == step), None)
    if st is None:
        raise ValueError('길드 시즌에 없는 단계: %s/%s' % (g['season']['id'], step))
    if st.get('unavailable'):
        raise ValueError(st['unavailable'])
    cfg = config(g, options, st)
    from .client_members import client_member_waves
    waves = client_member_waves(st, cfg, lambda s: scale_stats(s, cfg['row']), 'guild', src)
    mode = {'BM_BOSS_KILL':'boss_kill', 'BM_KILL_ALL':'all_kill'}.get(st['mode'])
    if not mode:
        raise ValueError('미지원 길드 승리 조건: ' + st['mode'])
    return waves, dict(content='guild', tab='길드 방어전', name='%s %d단계' % (g['season']['label'],step),
                       level=st['battleLevel'], recommended_power=st['power'], wave_count=len(waves),
                       battle_mode=mode, turn_limit=st['turnLimit'], guild=dict(options, seasonId=g['season']['id'], step=step),
                       guild_score={k:st[k] for k in ('base','bossKill','kill','eliteKill')})


def base_points(battle, points):
    """NKM:17376-17392. 보스마다 비율 정수화, 일반·엘리트는 실제 처치 수."""
    total = points['base']
    for u in battle.all_foes:
        if u.d.boss:
            maximum = int(u.maxhp)
            lost = maximum - max(0, int(u.hp))
            total += points['bossKill'] * (lost * 10000 // maximum) // 10000
        elif u.dead:
            total += points['eliteKill'] if u.d.grade == '정예' else points['kill']
    return total
