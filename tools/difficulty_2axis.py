"""
REBOUND 2-Axis Difficulty Analyzer (tools/difficulty_2axis.py)

Evaluates every REBOUND puzzle along two orthogonal human cognitive axes:
  1. `logic` (역산 / Subgoal Chain):
     - Pure backward prerequisite chain depth (`chain_depth`, merging multi-pump pushes & excluding floor-walking noise)
     - Crate & charge role flips (`role_flips`: multi-axis/multi-role crate reuse + rotated charge conversions)
     - Distinct board/rule subgoal count (`subgoals`)
  2. `routing` (동선 / Parity Navigation):
     - Key-lock parity detour steps (`detour_steps`: actual walk steps minus static shortest grid distance between subgoals)
     - Simultaneous multi-lock tightrope load (`multi_lock_load`: walking with 2..4 keys locked at once + remote rebound leaps)
     - State-space deadlock / tightrope hazard (`hazard_bonus`)

Total score (`score = round((logic + routing + 0.12 * min(logic, routing)) * 2) / 2`) maps cleanly onto the tier palette (`getTierInfo`):
  - `< 31.0`    : None (clean stone keycap — early/mid Standard)
  - `31.0..44.5` : Blue (`tier-hard` #2f6ea6 — late Standard bosses & early Prime entry)
  - `45.0..74.5` : Coral (`tier-boss` #df5a43 — Prime core & bosses)
  - `75.0..94.5` : Purple (`tier-ultra` #7350b8 — VI'-8 finale, EX-I, EX-II)
  - `95.0..184.5`: Crimson (`tier-mythic` #b81858 — CHALLENGE / extreme)
  - `185.0+`     : Onyx (`tier-abyss` #1e2229 — abyssal)
"""
from __future__ import annotations

# 난이도는 플레이 시간의 실측값이 아니라 해법에서 추출한 설계 지표다.
# logic은 준비/역할 전환, routing은 충전 관리/우회 부담을 추정한다.
# 계수를 바꾸면 본편 score와 데일리 생성 선별 결과가 함께 달라지므로 전체 분포를 재확인한다.
# rebound_verifier도 점수 계산 시 이 모듈을 가져온다. 상단에서 검증 함수를 실행하지 않는다.

import argparse
import math
import os
import sys
from collections import deque
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Set, Tuple

import rebound_verifier as rv

DIR_KO = {'U': '↑', 'D': '↓', 'L': '←', 'R': '→'}


@dataclass
class StepTrace:
    step_idx: int
    key: str
    move_dir: str
    was_locked: bool
    p_before: Tuple[int, int]
    p_after: Tuple[int, int]
    blocked: bool
    bumped_kind: str
    bumped_pos: Optional[Tuple[int, int]]
    bumped_crate_id: Optional[int]
    pushed_crate_id: Optional[int]
    crate_from: Optional[Tuple[int, int]]
    crate_to: Optional[Tuple[int, int]]
    crate_heavy: bool
    cracked_pos: Optional[Tuple[int, int]]
    rotated_pos: Optional[Tuple[int, int]]
    reset_pos: Optional[Tuple[int, int]]


@dataclass
class CleanGoal:
    gid: int
    kind: str
    s0: int
    s1: int
    label: str
    weight: float


# path는 실제 이동 방향이 아닌 누른 키의 열이다. 충전 반전과 기믹 소모를 순서대로 추적한다.
def trace_solution(lines: Sequence[str], path: str) -> List[StepTrace]:
    H, W = len(lines), len(lines[0])
    px = py = -1
    crates: Dict[Tuple[int, int], Tuple[int, bool]] = {}
    cid_seq = 0
    cracks: Set[Tuple[int, int]] = set()
    rots: Set[Tuple[int, int]] = set()
    rsts: Set[Tuple[int, int]] = set()

    for y in range(H):
        for x in range(W):
            ch = lines[y][x]
            if ch == '@':
                px, py = x, y
            elif ch in ('□', '■'):
                cid_seq += 1
                crates[(x, y)] = (cid_seq, ch == '■')
            elif ch == '▤':
                cracks.add((x, y))
            elif ch == '↻':
                rots.add((x, y))
            elif ch == '◇':
                rsts.add((x, y))

    locks = {k: False for k in 'UDLR'}
    traces: List[StepTrace] = []

    for idx, k in enumerate(path):
        was = locks[k]
        mdir = rv.OPP[k] if was else k
        dx, dy = rv.DIRS[mdir]
        nx, ny = px + dx, py + dy

        blk = False
        b_kind = ''
        b_pos = None
        b_cid = None
        p_cid = None
        c_from = None
        c_to = None
        c_hv = False
        ck_pos = None
        rt_pos = None
        rs_pos = None

        if lines[ny][nx] == '#':
            blk = True
            b_kind = 'wall'
            b_pos = (nx, ny)
        elif (nx, ny) in cracks:
            blk = True
            b_kind = 'crack'
            b_pos = (nx, ny)
            ck_pos = (nx, ny)
            cracks.remove((nx, ny))
        elif (nx, ny) in crates:
            cid, hv = crates[(nx, ny)]
            bx, by = nx + dx, ny + dy
            if (hv and not was) or lines[by][bx] == '#' or (bx, by) in crates or (bx, by) in cracks:
                blk = True
                b_kind = 'crate'
                b_pos = (nx, ny)
                b_cid = cid
            else:
                del crates[(nx, ny)]
                crates[(bx, by)] = (cid, hv)
                p_cid = cid
                c_from = (nx, ny)
                c_to = (bx, by)
                c_hv = hv

        p_before = (px, py)
        if not blk:
            px, py = nx, ny
        p_after = (px, py)

        locks[k] = not was

        if not blk and (px, py) in rots:
            rots.remove((px, py))
            rt_pos = (px, py)
            locks = {'U': locks['L'], 'R': locks['U'], 'D': locks['R'], 'L': locks['D']}
        if not blk and (px, py) in rsts:
            rsts.remove((px, py))
            rs_pos = (px, py)
            locks = {kk: False for kk in 'UDLR'}

        traces.append(StepTrace(
            step_idx=idx,
            key=k,
            move_dir=mdir,
            was_locked=was,
            p_before=p_before,
            p_after=p_after,
            blocked=blk,
            bumped_kind=b_kind,
            bumped_pos=b_pos,
            bumped_crate_id=b_cid,
            pushed_crate_id=p_cid,
            crate_from=c_from,
            crate_to=c_to,
            crate_heavy=c_hv,
            cracked_pos=ck_pos,
            rotated_pos=rt_pos,
            reset_pos=rs_pos,
        ))
    return traces


def _grid_dist(lines: Sequence[str], a: Tuple[int, int], b: Tuple[int, int]) -> int:
    if a == b:
        return 0
    H, W = len(lines), len(lines[0])
    q = deque([(a[0], a[1], 0)])
    vis = {a}
    while q:
        x, y, d = q.popleft()
        for dx, dy in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            nx, ny = x + dx, y + dy
            if (nx, ny) == b:
                return d + 1
            if 0 <= nx < W and 0 <= ny < H and lines[ny][nx] != '#' and (nx, ny) not in vis:
                vis.add((nx, ny))
                q.append((nx, ny, d + 1))
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def analyze_human_flow(lines: Sequence[str], path: str) -> dict:
    traces = trace_solution(lines, path)
    n_steps = len(traces)
    if n_steps == 0:
        return {'par': 0, 'subgoals': 0, 'chain_depth': 0.0, 'raw_depth': 0, 'role_flips': 0, 'chain': []}

    init_crates: Dict[int, Tuple[int, int, str]] = {}
    cid_seq = 0
    goal_pos = (-1, -1)
    has_any_gimmick = False
    for y, r in enumerate(lines):
        for x, ch in enumerate(r):
            if ch in rv.GIMMICK_CHARS:
                has_any_gimmick = True
            if ch in ('□', '■'):
                cid_seq += 1
                init_crates[cid_seq] = (x, y, ch)
            elif ch == '★':
                goal_pos = (x, y)

    lock_born: Dict[str, Optional[Tuple[int, List[int]]]] = {k: None for k in 'UDLR'}
    step_lock_consumer: Dict[int, Tuple[int, List[int]]] = {}
    consumed_to_born: Dict[int, Tuple[int, List[int]]] = {}

    for i, tr in enumerate(traces):
        k = tr.key
        if not tr.was_locked:
            lock_born[k] = (i, [])
        else:
            if lock_born[k] is not None:
                bs, rts = lock_born[k]
                step_lock_consumer[bs] = (i, list(rts))
                consumed_to_born[i] = (bs, list(rts))
            lock_born[k] = None

        if tr.rotated_pos is not None:
            lock_born = {
                'U': (lock_born['L'][0], lock_born['L'][1] + [i]) if lock_born['L'] else None,
                'R': (lock_born['U'][0], lock_born['U'][1] + [i]) if lock_born['U'] else None,
                'D': (lock_born['R'][0], lock_born['R'][1] + [i]) if lock_born['R'] else None,
                'L': (lock_born['D'][0], lock_born['D'][1] + [i]) if lock_born['D'] else None,
            }
        if tr.reset_pos is not None:
            lock_born = {kk: None for kk in 'UDLR'}

    nodes: List[CleanGoal] = []
    edges: Set[Tuple[int, int, str]] = set()
    step_to_gid: List[Optional[int]] = [None] * n_steps

    def add_node(kind: str, s0: int, s1: int, label: str, weight: float = 1.0) -> int:
        gid = len(nodes)
        nodes.append(CleanGoal(gid=gid, kind=kind, s0=s0, s1=s1, label=label, weight=weight))
        return gid

    crate_pos_origin: Dict[int, int] = {}
    cell_opened_by: Dict[Tuple[int, int], int] = {}
    last_push_info: Optional[Tuple[int, int, str]] = None
    only_pump_since_last_push = False

    crate_push_phases: Dict[int, List[str]] = {cid: [] for cid in init_crates}
    crate_used_as_stopper: Set[int] = set()
    rotated_charge_uses = 0

    for i, tr in enumerate(traces):
        k = tr.key
        is_imm_kk_1 = (
            not tr.was_locked and tr.blocked and tr.bumped_kind == 'wall'
            and i + 1 < n_steps and traces[i + 1].key == k and traces[i + 1].was_locked
            and traces[i + 1].pushed_crate_id is None and traces[i + 1].cracked_pos is None
        )

        if tr.pushed_crate_id is not None:
            cid = tr.pushed_crate_id
            sym = '■' if tr.crate_heavy else '□'
            if last_push_info is not None and last_push_info[1] == cid and last_push_info[2] == tr.move_dir and only_pump_since_last_push:
                gid = last_push_info[0]
                nodes[gid].s1 = i
                nodes[gid].label = f"{sym}#{cid} 배치 ({DIR_KO[tr.move_dir]} → {tr.crate_to})"
            else:
                if not crate_push_phases[cid] or crate_push_phases[cid][-1] != tr.move_dir:
                    crate_push_phases[cid].append(tr.move_dir)
                gid = add_node('PUSH', i, i, f"{sym}#{cid} 배치 ({DIR_KO[tr.move_dir]} → {tr.crate_to})", 1.0)
                if cid in crate_pos_origin and crate_pos_origin[cid] != gid:
                    edges.add((crate_pos_origin[cid], gid, f'{sym}#{cid} 재조작'))
                last_push_info = (gid, cid, tr.move_dir)
                only_pump_since_last_push = True

            step_to_gid[i] = gid
            if tr.crate_to in cell_opened_by and cell_opened_by[tr.crate_to] != gid:
                edges.add((cell_opened_by[tr.crate_to], gid, f'{tr.crate_to} 자리 비우기'))
            crate_pos_origin[cid] = gid
            if tr.crate_from is not None:
                cell_opened_by[tr.crate_from] = gid
            continue

        if tr.cracked_pos is not None:
            last_push_info = None
            only_pump_since_last_push = False
            mode_s = '반동 소거+개통' if tr.was_locked else f'{DIR_KO[k]} 장전+개통'
            gid = add_node('CRACK', i, i, f"▤ 파쇄 {tr.cracked_pos} ({mode_s})", 1.0)
            step_to_gid[i] = gid
            cell_opened_by[tr.cracked_pos] = gid
            continue

        if tr.blocked and tr.bumped_kind == 'crate' and tr.bumped_crate_id is not None:
            bcid = tr.bumped_crate_id
            bsym = init_crates[bcid][2]
            feeds_important = False
            if not tr.was_locked and i in step_lock_consumer:
                cs, rts = step_lock_consumer[i]
                ctr = traces[cs]
                if rts or ctr.pushed_crate_id is not None or ctr.cracked_pos is not None or ctr.p_after == goal_pos:
                    feeds_important = True
            if bcid in crate_pos_origin or feeds_important:
                last_push_info = None
                only_pump_since_last_push = False
                crate_used_as_stopper.add(bcid)
                act_s = f'{DIR_KO[k]} 반동 제동' if tr.was_locked else f'{DIR_KO[k]} 반동 장전'
                if nodes and nodes[-1].kind == 'BUMP_CRATE' and f'{bsym}#{bcid}' in nodes[-1].label and (i - nodes[-1].s1) <= 2:
                    gid = nodes[-1].gid
                    nodes[gid].s1 = i
                else:
                    gid = add_node('BUMP_CRATE', i, i, f"{bsym}#{bcid} 받침대 삼아 {act_s}", 1.0)
                step_to_gid[i] = gid
                if bcid in crate_pos_origin and crate_pos_origin[bcid] != gid:
                    edges.add((crate_pos_origin[bcid], gid, f'{bsym}#{bcid} 받침대 사전 배치'))
                continue

        if tr.rotated_pos is not None:
            last_push_info = None
            only_pump_since_last_push = False
            gid = add_node('ROTATE', i, i, f"↻ 회전판 {tr.rotated_pos}", 1.0)
            step_to_gid[i] = gid
            continue

        if tr.reset_pos is not None:
            last_push_info = None
            only_pump_since_last_push = False
            gid = add_node('RESET', i, i, f"◇ 리셋 {tr.reset_pos}", 1.0)
            step_to_gid[i] = gid
            for prev in nodes[:-1]:
                if prev.kind in ('PUSH', 'CRACK', 'ROTATE'):
                    edges.add((prev.gid, gid, '리셋 전 사전 세팅'))
            continue

        if tr.blocked and tr.bumped_kind == 'wall' and not is_imm_kk_1:
            if not tr.was_locked and i in step_lock_consumer:
                cs, rts = step_lock_consumer[i]
                ctr = traces[cs]
                if (
                    not rts
                    and ctr.pushed_crate_id is not None
                    and last_push_info is not None
                    and ctr.pushed_crate_id == last_push_info[1]
                    and ctr.move_dir == last_push_info[2]
                ):
                    step_to_gid[i] = last_push_info[0]
                    continue

                if rts or ctr.pushed_crate_id is not None or ctr.cracked_pos is not None or ctr.p_after == goal_pos:
                    if rts or (cs - i) >= 3:
                        last_push_info = None
                        only_pump_since_last_push = False
                        gid = add_node('REMOTE_CHARGE', i, i, f"벽에서 {DIR_KO[k]} 원격 장전", 0.75 if not rts else 1.0)
                        step_to_gid[i] = gid
                        continue

                if not has_any_gimmick and (cs - i) >= 2:
                    gid = add_node('WALK_SETUP', i, i, f"벽에서 {DIR_KO[k]} 원격 장전", 0.7)
                    step_to_gid[i] = gid
                    continue

        if tr.p_after == goal_pos and i == n_steps - 1:
            last_push_info = None
            only_pump_since_last_push = False
            g_gid = add_node('GOAL', i, i, f"★ 골대 진입 {goal_pos}", 0.0)
            step_to_gid[i] = g_gid

    if not nodes or nodes[-1].kind != 'GOAL':
        g_gid = add_node('GOAL', n_steps - 1, n_steps - 1, f"★ 골대 진입 {goal_pos}", 0.0)
        step_to_gid[n_steps - 1] = g_gid
    else:
        g_gid = nodes[-1].gid

    for cs, (bs, rts) in consumed_to_born.items():
        dst = step_to_gid[cs]
        if dst is None:
            continue
        src = step_to_gid[bs]
        k_used = traces[cs].key
        if rts:
            rotated_charge_uses += 1
            prev_g = src
            for rs in rts:
                rg = step_to_gid[rs]
                if prev_g is not None and rg is not None and prev_g < rg:
                    edges.add((prev_g, rg, '장전 후 ↻ 진입'))
                if rg is not None:
                    prev_g = rg
            if prev_g is not None and prev_g < dst:
                edges.add((prev_g, dst, f'↻ 변환된 {DIR_KO[k_used]} 반동 사용'))
        else:
            if src is not None and src < dst:
                edges.add((src, dst, f'{DIR_KO[k_used]} 장전 사용'))

    pending_open_gids: Set[int] = set()
    for i, tr in enumerate(traces):
        for pos in (tr.p_before, tr.p_after):
            if pos in cell_opened_by:
                og = cell_opened_by[pos]
                if nodes[og].s1 < i:
                    pending_open_gids.add(og)
        cg = step_to_gid[i]
        if cg is not None:
            for og in list(pending_open_gids):
                if og < cg:
                    edges.add((og, cg, '개통된 길 통과'))
            if cg != g_gid:
                pending_open_gids.clear()

    n_nodes = len(nodes)
    dag_adj: Dict[int, List[Tuple[int, str]]] = {u: [] for u in range(n_nodes)}
    seen_pairs: Set[Tuple[int, int]] = set()
    for u, v, r_str in sorted(edges):
        if 0 <= u < v < n_nodes and (u, v) not in seen_pairs:
            seen_pairs.add((u, v))
            dag_adj[u].append((v, r_str))

    if n_nodes >= 2:
        in_goal = sum(1 for u in range(g_gid) for (v, _) in dag_adj[u] if v == g_gid)
        if in_goal == 0:
            dag_adj[g_gid - 1].append((g_gid, '세팅 완료 후 골인'))
            seen_pairs.add((g_gid - 1, g_gid))

    dp_w = [nd.weight for nd in nodes]
    dp_cnt = [1 if nd.kind != 'GOAL' else 0 for nd in nodes]
    dp_prev: List[Optional[Tuple[int, str]]] = [None] * n_nodes

    for u in range(n_nodes):
        for v, r_str in dag_adj[u]:
            cand_w = dp_w[u] + nodes[v].weight
            if cand_w > dp_w[v] or (cand_w == dp_w[v] and dp_cnt[u] + (1 if nodes[v].kind != 'GOAL' else 0) > dp_cnt[v]):
                dp_w[v] = cand_w
                dp_cnt[v] = dp_cnt[u] + (1 if nodes[v].kind != 'GOAL' else 0)
                dp_prev[v] = (u, r_str)

    best_end = max(range(n_nodes), key=lambda x: (dp_w[x], dp_cnt[x]))
    chain_depth_w = round(dp_w[best_end], 1)
    raw_depth = dp_cnt[best_end]

    chain_lines: List[str] = []
    cur: Optional[int] = best_end
    why_later: Optional[str] = None
    while cur is not None:
        nd = nodes[cur]
        st_s = f"수#{nd.s0+1}" if nd.s0 == nd.s1 else f"수#{nd.s0+1}~{nd.s1+1}"
        if why_later is None:
            chain_lines.append(f"[최종] ({st_s}) {nd.label}")
        else:
            chain_lines.append(f"  ↑ ({why_later}) 이를 위해 ({st_s}) {nd.label}")
        if dp_prev[cur] is not None:
            cur, why_later = dp_prev[cur]
        else:
            cur = None

    role_flips = rotated_charge_uses
    for cid in init_crates:
        ph = len(crate_push_phases[cid])
        if ph >= 2:
            role_flips += (ph - 1)
        if ph >= 1 and cid in crate_used_as_stopper:
            role_flips += 1

    raw_subgoals = sum(1 for nd in nodes if nd.kind != 'GOAL')
    return {
        'par': n_steps,
        'subgoals': raw_subgoals,
        'chain_depth': chain_depth_w,
        'raw_depth': raw_depth,
        'role_flips': role_flips,
        'chain': chain_lines,
    }


# path를 넘기면 그 입력열을 평가한다. 이 함수가 넘겨받은 해법의 최단성을 다시 증명하지는 않는다.
# 비교용 점수에는 검증된 최단 입력을 사용한다. None은 점수 0이 아니라 산출 불가를 뜻한다.
def score_two_axes(lines: Sequence[str], path: Optional[str] = None, max_full_states: int = 45000) -> Optional[Dict[str, object]]:
    if path is None:
        res = rv.solve_bfs(lines, max_states=2500000)
        if res.status != rv.SOLVED or not res.path:
            return None
        path = res.path

    flow = analyze_human_flow(lines, path)
    traces = trace_solution(lines, path)
    n_steps = len(traces)
    if n_steps == 0:
        return None

    logic_raw = (
        5.2 * flow['chain_depth']
        + 3.2 * flow['role_flips']
        + 1.8 * flow['subgoals']
    )

    waypoints: List[Tuple[int, Tuple[int, int]]] = [(0, traces[0].p_before)]
    locks = {k: False for k in 'UDLR'}
    born_at: Dict[str, int] = {}
    multi_lock_load = 0
    remote_leaps = 0

    for i, tr in enumerate(traces):
        cur_locked_cnt = sum(1 for v in locks.values() if v)
        if cur_locked_cnt >= 2:
            multi_lock_load += (cur_locked_cnt - 1)

        if tr.was_locked and not tr.blocked:
            b_step = born_at.get(tr.key, i)
            if (i - b_step) >= 2:
                remote_leaps += 1

        if not tr.was_locked:
            born_at[tr.key] = i
        else:
            born_at.pop(tr.key, None)

        locks[tr.key] = not tr.was_locked
        if tr.rotated_pos is not None:
            locks = {'U': locks['L'], 'R': locks['U'], 'D': locks['R'], 'L': locks['D']}
            nb = {}
            if 'L' in born_at:
                nb['U'] = born_at['L']
            if 'U' in born_at:
                nb['R'] = born_at['U']
            if 'R' in born_at:
                nb['D'] = born_at['R']
            if 'D' in born_at:
                nb['L'] = born_at['D']
            born_at = nb
        if tr.reset_pos is not None:
            locks = {kk: False for kk in 'UDLR'}
            born_at.clear()

        is_event = (
            tr.pushed_crate_id is not None
            or tr.cracked_pos is not None
            or tr.rotated_pos is not None
            or tr.reset_pos is not None
            or (tr.blocked and tr.bumped_kind == 'crate')
            or i == n_steps - 1
        )
        if is_event:
            waypoints.append((i + 1, tr.p_after))

    detour_steps = 0
    direct_steps = 0
    for idx_w in range(len(waypoints) - 1):
        s_a, pos_a = waypoints[idx_w]
        s_b, pos_b = waypoints[idx_w + 1]
        seg_len = s_b - s_a
        g_d = _grid_dist(lines, pos_a, pos_b)
        eff_direct = max(1, g_d) if seg_len >= 1 else 0
        direct_steps += eff_direct
        detour_steps += max(0, seg_len - eff_direct)

    # State-space hazard probe (lightweight BFS without DP chunks)
    hazard_bonus = _compute_hazard_bonus(lines, path=path, max_full_states=max_full_states)
    eff_direct_steps = direct_steps if direct_steps <= 20 else 20.0 + (direct_steps - 20) ** 0.75

    routing_raw = (
        1.15 * detour_steps
        + 0.45 * eff_direct_steps
        + 0.42 * multi_lock_load
        + 0.90 * remote_leaps
        + hazard_bonus
    )

    logic_score = round(0.55 * logic_raw, 1)
    routing_score = round(0.55 * routing_raw, 1)
    synergy = 0.12 * min(logic_score, routing_score)
    total_score = round((logic_score + routing_score + synergy) * 2) / 2

    if logic_score < 8 and routing_score < 12:
        tag = 'entry'
    elif logic_score >= routing_score * 1.30:
        tag = 'logic'
    elif routing_score >= logic_score * 1.35:
        tag = 'routing'
    else:
        tag = 'balanced'

    return {
        'P': int(n_steps),
        'logic': logic_score,
        'routing': routing_score,
        'chain_depth': flow['raw_depth'],
        'subgoals': flow['subgoals'],
        'role_flips': flow['role_flips'],
        'detour_steps': detour_steps,
        'multi_lock_load': multi_lock_load,
        'remote_leaps': remote_leaps,
        'profile': tag,
        'score': total_score,
        'chain': flow['chain'],
    }


def _compute_hazard_bonus(lines: Sequence[str], path: Optional[str] = None, max_full_states: int = 45000) -> float:
    from collections import defaultdict
    R_rows, C_cols = len(lines), len(lines[0])
    px = py = -1
    goal = None
    init_crates, init_cracks, init_rots, init_rsts = [], [], [], []
    for y in range(R_rows):
        for x in range(C_cols):
            ch = lines[y][x]
            if ch == '@':
                px, py = x, y
            elif ch == '★':
                goal = (x, y)
            elif ch in ('□', '■'):
                init_crates.append((x, y, ch == '■'))
            elif ch == '▤':
                init_cracks.append((x, y))
            elif ch == '↻':
                init_rots.append((x, y))
            elif ch == '◇':
                init_rsts.append((x, y))
    if px < 0 or goal is None:
        return 0.0

    init_crates.sort()
    init_cracks.sort()
    init_rots.sort()
    init_rsts.sort()

    bit = {'U': 1, 'D': 2, 'L': 4, 'R': 8}
    rot_map = [0] * 16
    for m in range(16):
        u, d, l, r = (m & 1) > 0, (m & 2) > 0, (m & 4) > 0, (m & 8) > 0
        rot_map[m] = (l * 1) | (r * 2) | (d * 4) | (u * 8)

    start_state = (px, py, 0, tuple(init_crates), tuple(init_cracks), tuple(init_rots), tuple(init_rsts))
    dist = {start_state: 0}
    rev_adj = defaultdict(list)
    q = deque([start_state])
    par: Optional[int] = None
    all_goals = []

    def step(st, k: str):
        cpx, cpy, lmask, crs, cks, rts, rsts = st
        was = bool(lmask & bit[k])
        m = rv.OPP[k] if was else k
        dx, dy = rv.DIRS[m]
        nx, ny = cpx + dx, cpy + dy
        blk = False
        ncrs, ncks = crs, cks
        if nx < 0 or nx >= C_cols or ny < 0 or ny >= R_rows or lines[ny][nx] == '#':
            blk = True
        elif (nx, ny) in cks:
            blk = True
            ncks = tuple(pt for pt in cks if pt != (nx, ny))
        else:
            cr_idx = next((idx_c for idx_c, c in enumerate(crs) if c[0] == nx and c[1] == ny), -1)
            if cr_idx != -1:
                hv = crs[cr_idx][2]
                bx, by = nx + dx, ny + dy
                if (hv and not was) or bx < 0 or bx >= C_cols or by < 0 or by >= R_rows or lines[by][bx] == '#' or any(c[0] == bx and c[1] == by for c in crs) or (bx, by) in cks:
                    blk = True
                else:
                    lst = list(crs)
                    lst[cr_idx] = (bx, by, hv)
                    lst.sort()
                    ncrs = tuple(lst)
        npx, npy = (cpx, cpy) if blk else (nx, ny)
        nlmask = lmask ^ bit[k]
        nrts, nrsts = rts, rsts
        if not blk:
            if (npx, npy) in rts:
                nrts = tuple(pt for pt in rts if pt != (npx, npy))
                nlmask = rot_map[nlmask]
            if (npx, npy) in rsts:
                nrsts = tuple(pt for pt in rsts if pt != (npx, npy))
                nlmask = 0
        return (npx, npy, nlmask, ncrs, ncks, nrts, nrsts)

    while q:
        st = q.popleft()
        d = dist[st]
        if par is not None and d >= par and len(dist) >= max_full_states:
            continue
        cpx, cpy = st[0], st[1]
        if (cpx, cpy) == goal:
            continue
        for k in rv.ORDER:
            nxt = step(st, k)
            npx, npy = nxt[0], nxt[1]
            rev_adj[nxt].append(st)
            if nxt not in dist:
                if par is not None and len(dist) >= max_full_states:
                    continue
                if len(dist) >= 200000:
                    return 16.0
                nd = d + 1
                dist[nxt] = nd
                if (npx, npy) == goal:
                    all_goals.append(nxt)
                    if par is None:
                        par = nd
                else:
                    if par is None or nd < par or len(dist) < max_full_states:
                        q.append(nxt)

    if par is None or not all_goals:
        return 16.0

    solvable = set(all_goals)
    bq = deque(all_goals)
    while bq:
        v = bq.popleft()
        for u in rev_adj[v]:
            if u not in solvable:
                solvable.add(u)
                bq.append(u)
    total_states = len(dist)
    solvable_states = max(1, len(solvable))
    dead_ratio = (total_states - solvable_states) / total_states if total_states else 0.0

    fatal_opt_rate = 0.0
    if path:
        opt_checked = 0
        opt_fatal = 0
        cur = start_state
        for k_sol in path:
            for k_alt in rv.ORDER:
                if k_alt == k_sol:
                    continue
                alt_nxt = step(cur, k_alt)
                if alt_nxt in dist:
                    opt_checked += 1
                    if alt_nxt not in solvable:
                        opt_fatal += 1
            cur = step(cur, k_sol)
        if opt_checked > 0:
            fatal_opt_rate = opt_fatal / opt_checked

    return 0.8 * math.log2(solvable_states) + 4.0 * dead_ratio + 6.0 * fatal_opt_rate


def main() -> None:
    parser = argparse.ArgumentParser(description='REBOUND 2-Axis Difficulty Analyzer (Logic + Routing)')
    parser.add_argument('--stage', type=str, default=None, help='Inspect specific stage label (e.g. "II-8", "VI\'-5") or 0-based index')
    args = parser.parse_args()

    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
    stages = rv.extract_stages_from_index_html(os.path.join(repo_root, 'index.html'))
    for st in stages:
        if args.stage and st['label'].lower() != args.stage.lower() and str(st['index']) != args.stage:
            continue
        res = rv.solve_bfs(st['map'], max_states=2500000)
        sd = score_two_axes(st['map'], res.path)
        if not sd:
            continue
        print(
            f"{st['label']:11s} | par={sd['P']:3d} | score={sd['score']:5.1f} "
            f"(역산={sd['logic']:4.1f} [깊이{sd['chain_depth']}·전환{sd['role_flips']}] + "
            f"동선={sd['routing']:5.1f} [우회{sd['detour_steps']}수]) [{sd['profile']}]"
        )
        if args.stage:
            for ln in sd['chain']:  # type: ignore[union-attr]
                print(' ', ln)


if __name__ == '__main__':
    main()
