"""
REBOUND Daily Puzzle Auto-Generator (tools/daily_generator.py)

Generates strictly verified REBOUND puzzles with deterministic, machine-independent seeding:
- Calendar / Week mode ('calendar' or 'week'): binds each puzzle to a real ISO date (YYYY-MM-DD),
  automatically selecting weekday (Mon-Fri: 1 gimmick, 12..20 moves) vs weekend (Sat-Sun: 2 gimmicks, 21..35 moves),
  with Mon-Fri rotating all 5 single gimmicks per ISO week and Sat-Sun using 2 distinct combos.
- Weekday-only ('weekday'): 1 gimmick, 12..20 moves
- Weekend-only ('weekend'): 2 distinct gimmicks, 21..35 moves

Determinism & CI safety:
- Loop bounds use deterministic `--max-attempts` (not wall-clock speed), so the same `--seed` and date
  always produce the exact same puzzle regardless of machine speed.
- Exits with non-zero code (1) and refuses to write partial/empty output if any requested slot fails.
"""

from __future__ import annotations

# 생성 파이프라인: 날짜별 기믹 계획 → 후보 지형 생성/변이 → 빠른 선별 → 엄격한 검증.
# 시간 대신 시도 횟수로 예산을 제한한다. 동일 결과에는 seed·날짜뿐 아니라 본편 맵 집합과
# 생성기/검증기 버전도 같아야 한다. 본편 갱신 뒤 재생성하면 날짜별 맵이 달라질 수 있다.

import argparse
import datetime as dt
import hashlib
import json
import os
import random
import sys
import time
from typing import Dict, List, Optional, Sequence, Set, Tuple

from difficulty_2axis import analyze_human_flow
from rebound_verifier import (
    GIMMICK_CHARS,
    SOLVED,
    VerifyReport,
    audit_clean_layout,
    canonical_map_key,
    fill_unreachable_tiles,
    load_existing_stage_keys,
    solve_bfs,
    verify_puzzle,
)

WEEKDAY_GIMMICKS: List[Dict[str, int]] = [
    {'□': 1},
    {'▤': 1},
    {'↻': 1},
    {'◇': 1},
    {'■': 1},
]

WEEKEND_COMBOS: List[Dict[str, int]] = [
    {'□': 1, '◇': 1},
    {'■': 1, '↻': 1},
    {'□': 1, '↻': 1},
    {'■': 1, '◇': 1},
    {'□': 1, '■': 1},
    {'▤': 1, '■': 1},
    {'▤': 1, '↻': 1},
    {'□': 1, '▤': 1},
]

WEEKDAY_SIZES: List[Tuple[int, int]] = [(5, 7), (6, 6), (6, 7), (6, 8), (7, 7)]
WEEKEND_SIZES: List[Tuple[int, int]] = [(6, 7), (6, 8), (7, 7), (7, 8), (7, 9), (8, 8)]
DAY_NAMES: Tuple[str, ...] = ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')


def _derived_rng(master_seed: int, namespace: str) -> random.Random:
    digest = hashlib.sha256(f'{master_seed}:{namespace}'.encode('utf-8')).digest()
    sub_seed = int.from_bytes(digest[:8], 'big')
    return random.Random(sub_seed)


def _schedule_for_date(
    master_seed: int,
    target_date: dt.date,
) -> Tuple[str, List[Dict[str, int]], int, int, List[Tuple[int, int]]]:
    """
    Pure function of (master_seed, target_date).
    Returns (slot_type, ordered_candidate_gimmicks, min_moves, max_moves, sizes)
    with zero dependency on surrounding batch context.
    """
    iso_year, iso_week, _ = target_date.isocalendar()
    week_rng = _derived_rng(master_seed, f'iso-week:{iso_year}-W{iso_week:02d}')

    wd_pool = [dict(x) for x in WEEKDAY_GIMMICKS]
    week_rng.shuffle(wd_pool)

    we_pool = [dict(x) for x in WEEKEND_COMBOS]
    week_rng.shuffle(we_pool)

    wd = target_date.weekday()  # 0=Mon .. 6=Sun
    if wd < 5:
        # Rotate starting at wd; avoid yesterday's scheduled gimmick ((wd - 1) % 5) on first fallback
        n = len(wd_pool)
        prev_idx = (wd - 1) % n
        ordered = [wd_pool[wd]] + [wd_pool[(wd + k) % n] for k in range(1, n) if (wd + k) % n != prev_idx]
        if prev_idx != wd:
            ordered.append(wd_pool[prev_idx])
        return ('weekday', ordered, 12, 20, WEEKDAY_SIZES)

    # Disjoint primary+fallback halves for Sat (even indices) vs Sun (odd indices)
    parity = wd - 5  # 0 for Sat, 1 for Sun
    own_half = we_pool[parity::2]
    other_half = we_pool[1 - parity::2]
    return ('weekend', own_half + other_half, 21, 35, WEEKEND_SIZES)


def _carve_architectural_walls(h: int, w: int, rng: random.Random) -> List[List[str]]:
    """
    Generates clean, border-anchored architectural room geometry (L-rooms, offset partitions,
    stepped corners, alcove shrines, buttress piers) instead of noisy random '#' pixels.
    """
    g = [['.'] * w for _ in range(h)]
    for x in range(w):
        g[0][x] = '#'
        g[h - 1][x] = '#'
    for y in range(h):
        g[y][0] = '#'
        g[y][w - 1] = '#'

    style = rng.randrange(6)
    if style == 0:
        # L-shaped room: 1 rectangular corner cutout + 0..2 short border buttresses
        max_cw = max(1, min(2, w - 4))
        max_ch = max(1, min(2, h - 4))
        cw = rng.randint(1, max_cw)
        ch = rng.randint(1, max_ch)
        top = rng.random() < 0.5
        left = rng.random() < 0.5
        for dy in range(ch):
            for dx in range(cw):
                ry = (1 + dy) if top else (h - 2 - dy)
                rx = (1 + dx) if left else (w - 2 - dx)
                g[ry][rx] = '#'
        for _ in range(rng.randint(0, 2)):
            side = rng.randrange(4)
            if side == 0 and w > 4:
                g[1][rng.randint(2, w - 3)] = '#'
            elif side == 1 and w > 4:
                g[h - 2][rng.randint(2, w - 3)] = '#'
            elif side == 2 and h > 4:
                g[rng.randint(2, h - 3)][1] = '#'
            elif side == 3 and h > 4:
                g[rng.randint(2, h - 3)][w - 2] = '#'
    elif style == 1:
        # Offset vertical partition wall with 1..2 wide doorways
        if w >= 6:
            px = rng.randint(2, w - 3)
            door_cnt = 1 if h <= 5 else rng.randint(1, 2)
            doors = set(rng.sample(range(1, h - 1), k=min(door_cnt, h - 2)))
            for y in range(1, h - 1):
                if y not in doors:
                    g[y][px] = '#'
        if rng.random() < 0.6:
            cy = 1 if rng.random() < 0.5 else (h - 2)
            cx = 1 if rng.random() < 0.5 else (w - 2)
            g[cy][cx] = '#'
    elif style == 2:
        # Offset horizontal gallery / split deck
        if h >= 6:
            py = rng.randint(2, h - 3)
            plen = rng.randint(2, max(2, w - 4))
            from_left = rng.random() < 0.5
            for k in range(1, plen + 1):
                rx = k if from_left else (w - 1 - k)
                g[py][rx] = '#'
        else:
            plen = rng.randint(1, max(1, w - 4))
            py = 1 if rng.random() < 0.5 else (h - 2)
            from_left = rng.random() < 0.5
            for k in range(1, plen + 1):
                g[py][k if from_left else (w - 1 - k)] = '#'
        if rng.random() < 0.6:
            g[1 if rng.random() < 0.5 else (h - 2)][rng.randint(1, w - 2)] = '#'
    elif style == 3:
        # Stepped corner terrace + opposite wall buttress
        top = rng.random() < 0.5
        left = rng.random() < 0.5
        y0 = 1 if top else (h - 2)
        y1 = 2 if top else (h - 3)
        x0 = 1 if left else (w - 2)
        x1 = 2 if left else (w - 3)
        g[y0][x0] = '#'
        if 1 <= x1 <= w - 2:
            g[y0][x1] = '#'
        if 1 <= y1 <= h - 2:
            g[y1][x0] = '#'
        if rng.random() < 0.7:
            oy = (h - 2) if top else 1
            ox = (w - 2) if left else 1
            g[oy][ox] = '#'
        if w >= 7 and rng.random() < 0.5:
            g[(h - 2) if top else 1][rng.randint(2, w - 3)] = '#'
    elif style == 4:
        # Border-grown clean spurs (2..4 wall spurs grown orthogonally from outer border)
        spur_cnt = rng.randint(2, 4)
        for _ in range(spur_cnt):
            side = rng.randrange(4)
            length = rng.randint(1, 2)
            if side == 0 and w > 4:
                x = rng.randint(1, w - 2)
                for dy in range(1, min(length + 1, h - 2)):
                    g[dy][x] = '#'
            elif side == 1 and w > 4:
                x = rng.randint(1, w - 2)
                for dy in range(1, min(length + 1, h - 2)):
                    g[h - 1 - dy][x] = '#'
            elif side == 2 and h > 4:
                y = rng.randint(1, h - 2)
                for dx in range(1, min(length + 1, w - 2)):
                    g[y][dx] = '#'
            elif side == 3 and h > 4:
                y = rng.randint(1, h - 2)
                for dx in range(1, min(length + 1, w - 2)):
                    g[y][w - 1 - dx] = '#'
    else:
        # Open courtyard with 1 central pillar + 1..2 border steps
        if h >= 6 and w >= 6:
            py = rng.randint(2, h - 3)
            px = rng.randint(2, w - 3)
            g[py][px] = '#'
        for _ in range(rng.randint(1, 2)):
            cy = 1 if rng.random() < 0.5 else (h - 2)
            cx = 1 if rng.random() < 0.5 else (w - 2)
            g[cy][cx] = '#'

    # Seal any ugly 2x2 diagonal '#' checkerboards (including corner kissing outer borders) before placing entities
    for _ in range(2):
        for y in range(0, h - 1):
            for x in range(0, w - 1):
                tl = g[y][x] == '#'
                tr = g[y][x + 1] == '#'
                bl = g[y + 1][x] == '#'
                br = g[y + 1][x + 1] == '#'
                if tl and br and not tr and not bl:
                    if 0 < y < h - 1 and 0 < x + 1 < w - 1 and (y == 1 or x + 1 == w - 2):
                        g[y][x + 1] = '#'
                    elif 0 < y + 1 < h - 1 and 0 < x < w - 1 and (y + 1 == h - 2 or x == 1):
                        g[y + 1][x] = '#'
                    elif 0 < y + 1 < h - 1 and 0 < x + 1 < w - 1:
                        g[y + 1][x + 1] = '.'
                    elif 0 < y < h - 1 and 0 < x < w - 1:
                        g[y][x] = '.'
                elif tr and bl and not tl and not br:
                    if 0 < y < h - 1 and 0 < x < w - 1 and (y == 1 or x == 1):
                        g[y][x] = '#'
                    elif 0 < y + 1 < h - 1 and 0 < x + 1 < w - 1 and (y + 1 == h - 2 or x + 1 == w - 2):
                        g[y + 1][x + 1] = '#'
                    elif 0 < y + 1 < h - 1 and 0 < x < w - 1:
                        g[y + 1][x] = '.'
                    elif 0 < y < h - 1 and 0 < x + 1 < w - 1:
                        g[y][x + 1] = '.'
    return g


def _is_multi_axis_crate_spot(g: Sequence[Sequence[str]], fx: int, fy: int) -> bool:
    """Require crates to sit on open floor cells with BOTH axes clear or >=3 non-wall neighbors (never a 1-wide rail/corner)."""
    uw = g[fy - 1][fx] == '#'
    dw = g[fy + 1][fx] == '#'
    lw = g[fy][fx - 1] == '#'
    rw = g[fy][fx + 1] == '#'
    return not ((uw or dw) and (lw or rw)) and not (uw and dw) and not (lw and rw)


def _random_board(
    h: int,
    w: int,
    wall_prob: float,
    gimmicks: Dict[str, int],
    rng: random.Random,
) -> Optional[List[str]]:
    _ = wall_prob  # preserved in signature for API compatibility
    g = _carve_architectural_walls(h, w, rng)

    pockets: List[Tuple[int, int]] = []
    open_floors: List[Tuple[int, int]] = []
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            if g[y][x] == '.':
                wa = (g[y - 1][x] == '#') + (g[y + 1][x] == '#') + (g[y][x - 1] == '#') + (g[y][x + 1] == '#')
                if wa == 4:
                    g[y][x] = '#'
                elif wa == 3:
                    pockets.append((x, y))
                else:
                    open_floors.append((x, y))

    # Seal excess 3-wall dead-end pockets so empty cul-de-sacs never accumulate
    rng.shuffle(pockets)
    while len(pockets) > 2:
        px, py = pockets.pop()
        g[py][px] = '#'

    floors = pockets + open_floors
    g_list: List[str] = []
    for ch, cnt in gimmicks.items():
        g_list.extend([ch] * cnt)

    need = 2 + len(g_list)
    if len(floors) < need + 4:
        return None

    # Place crates first on open multi-axis cells, and occupy 3-wall pockets with ★ / ◇ / ↻ when available
    crates = [ch for ch in g_list if ch in ('□', '■')]
    others = [ch for ch in g_list if ch not in ('□', '■')]

    rng.shuffle(open_floors)
    used: Set[Tuple[int, int]] = set()

    for ch in crates:
        spots = [(fx, fy) for (fx, fy) in open_floors if (fx, fy) not in used and _is_multi_axis_crate_spot(g, fx, fy)]
        if not spots:
            return None
        cx, cy = spots[0]
        g[cy][cx] = ch
        used.add((cx, cy))

    # Prefer putting ★ (or non-crate gimmicks) in a 3-wall alcove so empty cul-de-sacs <= 1, NEVER trapping @ in a 1-cell plug
    avail_all = [pt for pt in (pockets + open_floors) if pt not in used]
    if len(avail_all) < 2 + len(others):
        return None

    gx, gy = avail_all[0]
    used.add((gx, gy))
    g[gy][gx] = '★'

    # Pick @ in open_floors (not a tight 3-wall pocket if possible) at distance >= 2 from ★
    start_cands = [pt for pt in open_floors if pt not in used and (abs(pt[0] - gx) + abs(pt[1] - gy) >= 2)]
    if not start_cands:
        start_cands = [pt for pt in avail_all if pt not in used and (abs(pt[0] - gx) + abs(pt[1] - gy) >= 2)]
    if not start_cands:
        return None
    sx, sy = rng.choice(start_cands)
    used.add((sx, sy))
    g[sy][sx] = '@'

    rem = [pt for pt in (pockets + open_floors) if pt not in used]
    rng.shuffle(rem)
    for i, ch in enumerate(others):
        ox, oy = rem[i]
        g[oy][ox] = ch

    board = fill_unreachable_tiles([''.join(r) for r in g])
    if len(board) < 4 or len(board[0]) < 4:
        return None
    if any(board.count(ch) for ch in ()) or sum(r.count('@') for r in board) != 1 or sum(r.count('★') for r in board) != 1:
        return None
    for ch, cnt in gimmicks.items():
        if sum(r.count(ch) for r in board) != cnt:
            return None
    return board


def _mutate_board(lines: Sequence[str], rng: random.Random) -> List[str]:
    g = [list(r) for r in lines]
    h, w = len(g), len(g[0])
    if h < 5 or w < 5:
        return list(lines)

    op = rng.random()
    if op < 0.55:
        # Border-connected architectural wall grow/trim (avoids floating '#' noise & diagonal checkerboards)
        grow_cands: List[Tuple[int, int]] = []
        trim_cands: List[Tuple[int, int]] = []
        for y in range(1, h - 1):
            for x in range(1, w - 1):
                if g[y][x] == '.':
                    adj_w = (g[y - 1][x] == '#') + (g[y + 1][x] == '#') + (g[y][x - 1] == '#') + (g[y][x + 1] == '#')
                    if 1 <= adj_w <= 3:
                        grow_cands.append((x, y))
                elif g[y][x] == '#':
                    adj_f = (g[y - 1][x] != '#') + (g[y + 1][x] != '#') + (g[y][x - 1] != '#') + (g[y][x + 1] != '#')
                    if adj_f >= 2:
                        trim_cands.append((x, y))
        if grow_cands and (not trim_cands or rng.random() < 0.5):
            x, y = rng.choice(grow_cands)
            g[y][x] = '#'
        elif trim_cands:
            x, y = rng.choice(trim_cands)
            g[y][x] = '.'
    else:
        specials = [(x, y) for y in range(1, h - 1) for x in range(1, w - 1) if g[y][x] not in ('.', '#')]
        dots = [(x, y) for y in range(1, h - 1) for x in range(1, w - 1) if g[y][x] == '.']
        if specials and dots:
            sx, sy = rng.choice(specials)
            moved_ch = g[sy][sx]
            if moved_ch in ('□', '■'):
                valid_dots = [(fx, fy) for (fx, fy) in dots if _is_multi_axis_crate_spot(g, fx, fy)]
                if not valid_dots:
                    return list(lines)
                dx, dy = rng.choice(valid_dots)
            else:
                dx, dy = rng.choice(dots)
            g[dy][dx], g[sy][sx] = moved_ch, '.'
    return [''.join(r) for r in g]


# 짧게 풀린다는 조건만으로 채택하지 않는다. 필요한 준비·상호작용이 있는지 추가 선별한다.
def _passes_daily_depth_gate(sd: Dict[str, object], gimmicks: Dict[str, int], is_weekend: bool) -> bool:
    """
    Enforces genuine 2-axis puzzle density so generated dailies aren't shallow 1-step chores:
      - Any puzzle with crates (`□` or `■`) MUST have `role_flips >= 1` and `chain_depth >= 2`
        (crates must change direction or act as a positioned bumper/stopper, never just pushed aside once).
      - Weekend (2-gimmick) puzzles MUST have `chain_depth >= 3` and `score >= 34.0` (both gimmicks interlocked).
      - Weekday (1-gimmick) puzzles MUST have `chain_depth >= 2` OR strong parity routing (`detour_steps >= 8` and `score >= 21.0`).
    """
    depth = int(sd.get('chain_depth', 0))  # type: ignore[arg-type]
    flips = int(sd.get('role_flips', 0))   # type: ignore[arg-type]
    detour = int(sd.get('detour_steps', 0))  # type: ignore[arg-type]
    score = float(sd.get('score', 0.0))    # type: ignore[arg-type]
    has_crate = (gimmicks.get('□', 0) + gimmicks.get('■', 0)) > 0

    if has_crate and (flips < 1 or depth < 2):
        return False
    if is_weekend:
        if depth < 3 or score < 34.0:
            return False
        if has_crate and (depth + flips) < 4:
            return False
    else:
        if score < 19.5:
            return False
        if depth < 2 and detour < 8:
            return False
    return True


def _candidate_quality(sd: Dict[str, object]) -> float:
    """Ranks verified Best-of-K candidates by backward reasoning richness + balanced routing."""
    logic = float(sd.get('logic', 0.0))      # type: ignore[arg-type]
    routing = float(sd.get('routing', 0.0))  # type: ignore[arg-type]
    depth = int(sd.get('chain_depth', 0))    # type: ignore[arg-type]
    flips = int(sd.get('role_flips', 0))     # type: ignore[arg-type]
    return 1.8 * logic + 0.9 * routing + 3.0 * depth + 2.5 * flips


def _fast_fitness(
    lines: Sequence[str],
    gimmicks: Dict[str, int],
    min_moves: int,
    max_moves: int,
    fast_max_states: int = 25000,
) -> Tuple[float, Optional[int]]:
    layout_flaws = audit_clean_layout(lines, require_multi_dir_crates=False)
    if len(layout_flaws) > 2:
        return -1.0, None

    res = solve_bfs(lines, max_states=fast_max_states)
    if res.status != SOLVED or res.moves is None or not res.path:
        return -1.0, None

    mv = res.moves
    mid = 0.5 * (min_moves + max_moves)
    flow = analyze_human_flow(lines, res.path)
    flow_bonus = min(6.5, 1.3 * flow['raw_depth'] + 1.4 * flow['role_flips'] + 0.35 * flow['subgoals'])

    if min_moves <= mv <= max_moves:
        fit = 10.0 - 1.5 * len(layout_flaws) + flow_bonus
    else:
        dist = (min_moves - mv) if mv < min_moves else (mv - max_moves)
        fit = max(0.0, 8.0 - 0.8 * dist) - 0.05 * abs(mv - mid) - 1.0 * len(layout_flaws) + 0.45 * flow_bonus

    if min_moves <= mv <= max_moves:
        rep = verify_puzzle(
            lines,
            min_moves=min_moves,
            max_moves=max_moves,
            max_states=fast_max_states,
            expected_gimmicks=gimmicks,
            forbid_redundant_border=False,
            enforce_clean_layout=True,
            compute_score=False,
        )
        fit += max(0.0, 12.0 - 3.0 * len(rep.reasons))

    return fit, mv


# 후보 채택 시 최종 검증을 통과해야 한다. 빠른 평가 점수는 검증 성공을 대체하지 않는다.
def generate_one(
    gimmicks: Dict[str, int],
    min_moves: int,
    max_moves: int,
    sizes: Sequence[Tuple[int, int]],
    rng: random.Random,
    seen_keys: Set[str],
    max_attempts: int = 1500,
    verify_max_states: int = 250000,
    hard_timeout_sec: Optional[float] = None,
    best_of_k: int = 3,
) -> Optional[Tuple[List[str], VerifyReport, int]]:
    """
    Deterministically searches up to `max_attempts` outer seeds, guiding evolution by 2-axis
    backward causal depth & role flips, and picking the richest puzzle out of `best_of_k` verified hits!
    """
    t0 = time.time()
    is_weekend = (sum(gimmicks.values()) >= 2 or min_moves >= 21)
    fast_cap = 25000 if not is_weekend else 35000

    strict_pool: List[Tuple[float, List[str], VerifyReport, int, str]] = []
    fallback_best: Optional[Tuple[float, List[str], VerifyReport, int, str]] = None
    local_found_keys: Set[str] = set()

    for attempt in range(1, max_attempts + 1):
        if hard_timeout_sec is not None and (time.time() - t0) > hard_timeout_sec:
            raise TimeoutError(f'Hard timeout ({hard_timeout_sec}s) exceeded at attempt {attempt}')

        h, w = rng.choice(sizes)
        wall_p = rng.uniform(0.20, 0.36)
        seed = _random_board(h, w, wall_p, gimmicks, rng)
        if not seed:
            continue

        fit, mv = _fast_fitness(seed, gimmicks, min_moves, max_moves, fast_max_states=fast_cap)
        if fit < 0:
            continue

        cur = seed
        cur_fit = fit

        steps = 38 if cur_fit >= 6.0 else 12
        accepted_this_seed = False
        for step in range(steps + 1):
            if step > 0:
                cand = _mutate_board(cur, rng)
                nfit, nmv = _fast_fitness(cand, gimmicks, min_moves, max_moves, fast_max_states=fast_cap)
                if nfit > cur_fit or (nfit == cur_fit and rng.random() < 0.25):
                    cur, cur_fit, mv = cand, nfit, nmv

            # `cur_fit >= 22.0` means 0 verify reasons (10 + 12) plus layout=0 & flow_bonus!
            if cur_fit >= 22.0:
                cleaned = fill_unreachable_tiles(cur)
                ckey = canonical_map_key(cleaned)
                if ckey in seen_keys or ckey in local_found_keys:
                    break
                rep = verify_puzzle(
                    cleaned,
                    min_moves=min_moves,
                    max_moves=max_moves,
                    max_states=verify_max_states,
                    expected_gimmicks=gimmicks,
                    enforce_clean_layout=True,
                    existing_keys=seen_keys,
                )
                if rep.ok and rep.score_detail is not None:
                    local_found_keys.add(ckey)
                    q = _candidate_quality(rep.score_detail)
                    if _passes_daily_depth_gate(rep.score_detail, gimmicks, is_weekend):
                        strict_pool.append((q, cleaned, rep, attempt, ckey))
                        accepted_this_seed = True
                        break
                    else:
                        if fallback_best is None or q > fallback_best[0]:
                            fallback_best = (q, cleaned, rep, attempt, ckey)
                        # Keep mutating this promising board to see if 1-2 more mutations deepen its causal chain!
                        cur_fit -= 0.5
                else:
                    cur_fit -= 1.5

        if accepted_this_seed and len(strict_pool) >= max(1, best_of_k):
            break

    if strict_pool:
        strict_pool.sort(key=lambda x: x[0], reverse=True)
        _, best_rows, best_rep, best_att, best_key = strict_pool[0]
        seen_keys.add(best_key)
        return best_rows, best_rep, best_att

    if fallback_best is not None:
        _, best_rows, best_rep, best_att, best_key = fallback_best
        seen_keys.add(best_key)
        return best_rows, best_rep, best_att

    return None


def parse_iso_date(val: str) -> dt.date:
    try:
        return dt.date.fromisoformat(val)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f'Invalid ISO date {val!r}; expected YYYY-MM-DD') from exc


def parse_gimmick_spec(spec: str) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for ch in spec:
        if ch in GIMMICK_CHARS:
            counts[ch] = counts.get(ch, 0) + 1
    if not counts:
        raise ValueError(f'No valid gimmick characters ({GIMMICK_CHARS}) found in {spec!r}')
    return counts


# 기본 날짜 모드에서는 앞 날짜 결과를 읽지 않는다. 단독/묶음 실행의 동일성을 지키기 위함이다.
# dedupe_batch=True는 중복 방지를 위해 이 성질을 의도적으로 포기하는 선택 옵션이다.
def generate_batch(
    mode: str,
    count: int,
    seed: int,
    existing_keys: Set[str],
    start_date: Optional[dt.date] = None,
    min_moves_override: Optional[int] = None,
    max_moves_override: Optional[int] = None,
    gimmick_override: Optional[Dict[str, int]] = None,
    max_attempts: int = 1500,
    hard_timeout_sec: Optional[float] = None,
    dedupe_batch: bool = False,
) -> List[dict]:
    """
    When generating by date (`cur_date is not None`) and `dedupe_batch=False` (default),
    each date is generated purely from `(seed, cur_date, existing_keys)` without mutating
    `seen_keys` across dates or reading earlier batch results — guaranteeing that generating
    a single date vs a multi-day range always yields the exact same puzzle for every date.
    """
    if count <= 0:
        raise ValueError(f'count must be >= 1, got {count}')

    base_existing = frozenset(existing_keys)
    shared_seen_keys = set(base_existing)
    results: List[dict] = []

    plan: List[Tuple[Optional[dt.date], str, List[Dict[str, int]], int, int, List[Tuple[int, int]], str]] = []

    if mode in ('calendar', 'week'):
        base_date = start_date if start_date is not None else dt.datetime.now(dt.timezone.utc).date()
        for i in range(count):
            cur_date = base_date + dt.timedelta(days=i)
            slot_type, cand_gims, lo, hi, sizes = _schedule_for_date(seed, cur_date)
            if min_moves_override is not None:
                lo = min_moves_override
            if max_moves_override is not None:
                hi = max_moves_override
            if gimmick_override is not None:
                cand_gims = [dict(gimmick_override)]
            plan.append((cur_date, slot_type, cand_gims, lo, hi, sizes, f'date:{cur_date.isoformat()}'))
    elif mode in ('weekday', 'weekend'):
        is_wd = (mode == 'weekday')
        default_lo, default_hi = (12, 20) if is_wd else (21, 35)
        lo = min_moves_override if min_moves_override is not None else default_lo
        hi = max_moves_override if max_moves_override is not None else default_hi
        base_pool = WEEKDAY_GIMMICKS if is_wd else WEEKEND_COMBOS
        sizes = WEEKDAY_SIZES if is_wd else WEEKEND_SIZES
        for i in range(count):
            cur_date = (start_date + dt.timedelta(days=i)) if start_date is not None else None
            if gimmick_override is not None:
                cand_gims = [dict(gimmick_override)]
            else:
                anchor = cur_date.toordinal() if cur_date is not None else i
                n = len(base_pool)
                prev_idx = (anchor - 1) % n
                cand_gims = [dict(base_pool[anchor % n])] + [
                    dict(base_pool[(anchor + k) % n]) for k in range(1, n) if (anchor + k) % n != prev_idx
                ]
                if prev_idx != (anchor % n):
                    cand_gims.append(dict(base_pool[prev_idx]))
            ns = f'{mode}:{cur_date.isoformat()}' if cur_date is not None else f'{mode}-idx:{i}'
            plan.append((cur_date, mode, cand_gims, lo, hi, sizes, ns))
    else:
        raise ValueError(f'Unknown mode: {mode}')

    for idx, (cur_date, slot_type, cand_gims, lo, hi, sizes, rng_ns) in enumerate(plan):
        if lo > hi:
            raise ValueError(f'Invalid move range [{lo}, {hi}] at slot #{idx + 1}')

        # Date-addressed slots use isolated base_existing unless --dedupe-batch is explicitly requested.
        # Dateless pool slots share shared_seen_keys so unindexed pools never contain duplicates.
        use_shared_dedupe = dedupe_batch or (cur_date is None)
        slot_seen = shared_seen_keys if use_shared_dedupe else set(base_existing)

        slot_rng = _derived_rng(seed, rng_ns)
        t_start = time.time()
        found = None
        chosen_gim = cand_gims[0]

        for cand_gim in cand_gims:
            found = generate_one(
                gimmicks=cand_gim,
                min_moves=lo,
                max_moves=hi,
                sizes=sizes,
                rng=slot_rng,
                seen_keys=slot_seen,
                max_attempts=max_attempts,
                hard_timeout_sec=hard_timeout_sec,
            )
            if found is not None:
                chosen_gim = cand_gim
                break

        elapsed = round(time.time() - t_start, 2)
        date_label = cur_date.isoformat() if cur_date else f'slot-{idx + 1}'
        if found is None:
            raise RuntimeError(
                f'Failed to generate {slot_type} puzzle for {date_label} (gimmicks={chosen_gim}, '
                f'moves={lo}..{hi}) within max_attempts={max_attempts}'
            )

        rows, rep, attempts_used = found
        sd = rep.score_detail or {}
        day_tag = DAY_NAMES[cur_date.weekday()] if cur_date else slot_type
        iso_week_str = None
        if cur_date is not None:
            iy, iw, _ = cur_date.isocalendar()
            iso_week_str = f'{iy}-W{iw:02d}'

        entry: Dict[str, object] = {
            'index': idx + 1,
            'date': cur_date.isoformat() if cur_date else None,
            'iso_week': iso_week_str,
            'day': day_tag,
            'slot': slot_type,
            'size': f'{len(rows)}x{len(rows[0])}',
            'gimmicks': rep.gimmick_counts,
            'par': rep.par,
            'score': sd.get('score'),
            'score_breakdown': sd,
            'answer': rep.formatted_path,
            'path': rep.path,
            'checks': rep.checks,
            'attempts_used': attempts_used,
            'map': rows,
        }
        results.append(entry)
        gim_str = '+'.join(f'{k}' if v == 1 else f'{k}x{v}' for k, v in rep.gimmick_counts.items())
        prefix = f'{cur_date.isoformat()} ({day_tag})' if cur_date else f'{day_tag}'
        print(
            f'[{idx + 1}/{count}] {prefix} [{slot_type}] | {entry["size"]} | {gim_str} | '
            f'par={rep.par} | score={sd.get("score")} | attempts={attempts_used} ({elapsed}s)',
            flush=True,
        )

    return results


# 완성된 내용만 같은 디렉터리의 임시 파일에서 교체해 실패 시 기존 파일을 보호한다.
def _atomic_write_json(path: str, payload: object) -> None:
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f'{abs_path}.tmp.{os.getpid()}'
    try:
        with open(tmp_path, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, abs_path)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description='REBOUND Daily Puzzle Auto-Generator')
    parser.add_argument(
        '--mode',
        choices=['calendar', 'week', 'weekday', 'weekend'],
        default='calendar',
        help='calendar/week (default): real ISO date schedule (Mon-Fri 1 gimmick <=20, Sat-Sun 2 gimmicks <=35)',
    )
    parser.add_argument('--date', type=parse_iso_date, default=None, help='Generate single puzzle for exact YYYY-MM-DD')
    parser.add_argument('--start-date', type=parse_iso_date, default=None, help='Start date YYYY-MM-DD (default: today UTC)')
    parser.add_argument('--count', type=int, default=7, help='Number of puzzles to generate (default: 7)')
    parser.add_argument('--seed', type=int, default=20261206, help='Deterministic master seed')
    parser.add_argument('--min-moves', type=int, default=None, help='Override minimum par moves')
    parser.add_argument('--max-moves', type=int, default=None, help='Override maximum par moves')
    parser.add_argument('--gimmicks', type=str, default=None, help='Specific gimmick chars, e.g. "□◇" or "■"')
    parser.add_argument('--max-attempts', type=int, default=1500, help='Deterministic outer attempts per slot (default: 1500)')
    parser.add_argument('--hard-timeout', type=float, default=None, help='Optional emergency abort timeout in seconds')
    parser.add_argument(
        '--dedupe-batch',
        action='store_true',
        help='Deduplicate across dates within the generated batch (trades strict per-date independence for batch uniqueness)',
    )
    parser.add_argument('--out', type=str, default=None, help='Optional output JSON path (written atomically only on full success)')
    args = parser.parse_args()

    if args.date is not None:
        start_date = args.date
        count = 1
    else:
        start_date = args.start_date
        count = args.count

    if count <= 0:
        print(f'ERROR: --count must be >= 1 (got {count})', file=sys.stderr)
        sys.exit(2)
    if args.max_attempts <= 0:
        print(f'ERROR: --max-attempts must be >= 1 (got {args.max_attempts})', file=sys.stderr)
        sys.exit(2)

    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
    index_path = os.path.join(repo_root, 'index.html')

    try:
        existing_keys = load_existing_stage_keys(index_path)
        print(f'Loaded {len(existing_keys)} canonical stage keys from index.html for deduplication.', flush=True)

        gim_override = parse_gimmick_spec(args.gimmicks) if args.gimmicks else None
        results = generate_batch(
            mode=args.mode,
            count=count,
            seed=args.seed,
            existing_keys=existing_keys,
            start_date=start_date,
            min_moves_override=args.min_moves,
            max_moves_override=args.max_moves,
            gimmick_override=gim_override,
            max_attempts=args.max_attempts,
            hard_timeout_sec=args.hard_timeout,
            dedupe_batch=args.dedupe_batch,
        )
    except Exception as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        sys.exit(1)

    if len(results) != count:
        print(f'ERROR: Expected {count} puzzles, generated {len(results)}', file=sys.stderr)
        sys.exit(1)

    if args.out:
        _atomic_write_json(args.out, results)
        print(f'\nSaved {len(results)} verified puzzles to {args.out}', flush=True)
    else:
        print('\n=== Generated Puzzles ===')
        for r in results:
            d_str = f"{r['date']} ({r['day']})" if r.get('date') else str(r['day'])
            print(f"\n#{r['index']} [{d_str}] {r['size']} | gimmicks={r['gimmicks']} | par={r['par']} | score={r['score']}")
            for row in r['map']:  # type: ignore[union-attr]
                print(f'  {row}')
            print(f"  answer: {r['answer']}")
            print(f"  checks: {r['checks']}")


if __name__ == '__main__':
    main()
