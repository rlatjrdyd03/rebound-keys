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

import argparse
import datetime as dt
import hashlib
import json
import os
import random
import sys
import time
from typing import Dict, List, Optional, Sequence, Set, Tuple

from rebound_verifier import (
    GIMMICK_CHARS,
    SOLVED,
    VerifyReport,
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


def _random_board(
    h: int,
    w: int,
    wall_prob: float,
    gimmicks: Dict[str, int],
    rng: random.Random,
) -> Optional[List[str]]:
    g = [['#'] * w for _ in range(h)]
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            g[y][x] = '#' if rng.random() < wall_prob else '.'

    floors = [(x, y) for y in range(1, h - 1) for x in range(1, w - 1) if g[y][x] == '.']
    g_list: List[str] = []
    for ch, cnt in gimmicks.items():
        g_list.extend([ch] * cnt)

    need = 2 + len(g_list)
    if len(floors) < need + 3:
        return None

    rng.shuffle(floors)
    sx, sy = floors[0]
    gx, gy = floors[1]
    if abs(sx - gx) + abs(sy - gy) < 2:
        return None
    g[sy][sx] = '@'
    g[gy][gx] = '★'

    for i, ch in enumerate(g_list):
        if ch in ('□', '■'):
            # Prefer non-corner floor cells with at least 1 pushable axis so crates are not dead walls on spawn
            pushable_spots = [
                (fx, fy) for (fx, fy) in floors[2 + i:]
                if g[fy][fx] == '.' and (
                    (g[fy - 1][fx] != '#' and g[fy + 1][fx] != '#') or
                    (g[fy][fx - 1] != '#' and g[fy][fx + 1] != '#')
                )
            ]
            if pushable_spots:
                x, y = pushable_spots[0]
                swap_idx = floors.index((x, y))
                floors[2 + i], floors[swap_idx] = floors[swap_idx], floors[2 + i]
            else:
                x, y = floors[2 + i]
        else:
            x, y = floors[2 + i]
        g[y][x] = ch

    return [''.join(r) for r in g]


def _mutate_board(lines: Sequence[str], rng: random.Random) -> List[str]:
    g = [list(r) for r in lines]
    h, w = len(g), len(g[0])
    if h < 5 or w < 5:
        return list(lines)

    op = rng.random()
    if op < 0.65:
        flips = 1 if rng.random() < 0.75 else 2
        cands = [(x, y) for y in range(1, h - 1) for x in range(1, w - 1) if g[y][x] in ('.', '#')]
        if cands:
            for _ in range(flips):
                x, y = rng.choice(cands)
                g[y][x] = '#' if g[y][x] == '.' else '.'
    else:
        specials = [(x, y) for y in range(1, h - 1) for x in range(1, w - 1) if g[y][x] not in ('.', '#')]
        dots = [(x, y) for y in range(1, h - 1) for x in range(1, w - 1) if g[y][x] == '.']
        if specials and dots:
            sx, sy = rng.choice(specials)
            moved_ch = g[sy][sx]
            if moved_ch in ('□', '■'):
                valid_dots = [
                    (fx, fy) for (fx, fy) in dots
                    if (g[fy - 1][fx] != '#' and g[fy + 1][fx] != '#') or
                       (g[fy][fx - 1] != '#' and g[fy][fx + 1] != '#')
                ]
                dx, dy = rng.choice(valid_dots) if valid_dots else rng.choice(dots)
            else:
                dx, dy = rng.choice(dots)
            g[dy][dx], g[sy][sx] = moved_ch, '.'
    return [''.join(r) for r in g]


def _fast_fitness(
    lines: Sequence[str],
    gimmicks: Dict[str, int],
    min_moves: int,
    max_moves: int,
    fast_max_states: int = 25000,
) -> Tuple[float, Optional[int]]:
    res = solve_bfs(lines, max_states=fast_max_states)
    if res.status != SOLVED or res.moves is None:
        return -1.0, None

    mv = res.moves
    mid = 0.5 * (min_moves + max_moves)
    if min_moves <= mv <= max_moves:
        fit = 10.0
    else:
        dist = (min_moves - mv) if mv < min_moves else (mv - max_moves)
        fit = max(0.0, 8.0 - 0.8 * dist) - 0.05 * abs(mv - mid)

    if min_moves <= mv <= max_moves:
        rep = verify_puzzle(
            lines,
            min_moves=min_moves,
            max_moves=max_moves,
            max_states=fast_max_states,
            expected_gimmicks=gimmicks,
            forbid_redundant_border=False,
            compute_score=False,
        )
        fit += max(0.0, 12.0 - 3.0 * len(rep.reasons))

    return fit, mv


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
) -> Optional[Tuple[List[str], VerifyReport, int]]:
    """
    Deterministically searches up to `max_attempts` outer seeds for a valid puzzle.
    If `hard_timeout_sec` is set and exceeded, raises TimeoutError (never silently alters RNG result).
    """
    t0 = time.time()
    fast_cap = 25000 if sum(gimmicks.values()) <= 1 else 35000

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

        steps = 35 if cur_fit >= 6.0 else 10
        for step in range(steps + 1):
            if step > 0:
                cand = _mutate_board(cur, rng)
                nfit, nmv = _fast_fitness(cand, gimmicks, min_moves, max_moves, fast_max_states=fast_cap)
                if nfit > cur_fit or (nfit == cur_fit and rng.random() < 0.25):
                    cur, cur_fit, mv = cand, nfit, nmv

            if cur_fit >= 21.5:
                cleaned = fill_unreachable_tiles(cur)
                ckey = canonical_map_key(cleaned)
                if ckey in seen_keys:
                    break
                rep = verify_puzzle(
                    cleaned,
                    min_moves=min_moves,
                    max_moves=max_moves,
                    max_states=verify_max_states,
                    expected_gimmicks=gimmicks,
                    existing_keys=seen_keys,
                )
                if rep.ok and rep.score_detail is not None:
                    seen_keys.add(ckey)
                    return cleaned, rep, attempt
                cur_fit -= 1.0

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
