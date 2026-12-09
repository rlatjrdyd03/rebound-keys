"""
REBOUND Puzzle Verifier & Scorer (tools/rebound_verifier.py)

Provides:
1. Exact REBOUND state transition & BFS solver distinguishing SOLVED / UNSOLVABLE / LIMIT.
2. Independent move-by-move replay verification.
3. Difficulty: difficulty_2axis is preferred; score_map_exact is the legacy fallback.
4. Structural sanity checks (rectangular grid, outer walls, redundant double borders, unreachable gimmicks).
5. Per-tile gimmick role & pre-reset preparation bypass checks.
"""

from __future__ import annotations

# 관리용 검증기이며 브라우저 실행 코드와는 별도 구현이다.
# 규칙 변경 시 index.html의 stepState와 이 파일의 solve_bfs/replay_verify를 함께 대조한다.
# SOLVED=해법 발견, UNSOLVABLE=전체 탐색 후 불가능, LIMIT=예산 소진으로 미확정이다.
# LIMIT를 불가능으로 간주하면 우회 가능한 맵을 '기믹 필수'라고 잘못 통과시킨다.

import argparse
import json
import math
import os
import re
import sys
from collections import deque
from dataclasses import dataclass, asdict
from typing import Dict, List, Optional, Sequence, Set, Tuple

DIRS: Dict[str, Tuple[int, int]] = {'U': (0, -1), 'D': (0, 1), 'L': (-1, 0), 'R': (1, 0)}
OPP: Dict[str, str] = {'U': 'D', 'D': 'U', 'L': 'R', 'R': 'L'}
ORDER: Tuple[str, ...] = ('U', 'D', 'L', 'R')
ARROW_SYM: Dict[str, str] = {'U': '↑', 'D': '↓', 'L': '←', 'R': '→'}

GIMMICK_CHARS: Tuple[str, ...] = ('□', '■', '▤', '↻', '◇')
ALLOWED_CHARS: Set[str] = {'#', '.', '@', '★', '□', '■', '▤', '↻', '◇', '⬚', '◌'}

SOLVED = 'SOLVED'
UNSOLVABLE = 'UNSOLVABLE'
LIMIT = 'LIMIT'


@dataclass
class SolveResult:
    status: str
    moves: Optional[int]
    path: Optional[str]
    visited: int


@dataclass
class VerifyReport:
    ok: bool
    reasons: List[str]
    warnings: List[str]
    par: Optional[int]
    path: Optional[str]
    formatted_path: Optional[str]
    visited: int
    gimmick_types: List[str]
    gimmick_counts: Dict[str, int]
    score_detail: Optional[Dict[str, float]]
    checks: Dict[str, str]


def format_arrows(path: str) -> str:
    arrows = ''.join(ARROW_SYM[k] for k in path)
    return ' '.join(arrows[i:i + 4] for i in range(0, len(arrows), 4))


def canonical_map_key(lines: Sequence[str]) -> str:
    """
    Returns a canonical string key for duplicate detection.
    If '↻' is present, all four rotations preserve clockwise behavior;
    reflections invert CW<->CCW and must not be treated as equivalent.
    Without '↻', all 8 dihedral symmetries are equivalent up to key renaming.
    """
    has_rot = any('↻' in r for r in lines)

    def rot90(g: List[str]) -> List[str]:
        h, w = len(g), len(g[0])
        return [''.join(g[h - 1 - y][x] for y in range(h)) for x in range(w)]

    def flip_h(g: List[str]) -> List[str]:
        return [r[::-1] for r in g]

    base = list(lines)
    variants: List[List[str]] = []
    cur = base
    for _ in range(4):
        variants.append(cur)
        if not has_rot:
            variants.append(flip_h(cur))
        cur = rot90(cur)
    return min('|'.join(v) for v in variants)


def extract_stages_from_index_html(index_html_path: str) -> List[Dict[str, object]]:
    """
    Brace-balanced extractor for `const STAGES = [...]` and `const CHAPTER_DEFS = [...]`
    in index.html. Raises ValueError if STAGES cannot be parsed or count mismatches CHAPTER_DEFS.
    """
    if not os.path.exists(index_html_path):
        raise FileNotFoundError(f'index.html not found: {index_html_path}')
    with open(index_html_path, 'r', encoding='utf-8') as f:
        html = f.read()

    m = re.search(r'const STAGES\s*=\s*\[(.*?)\n\];', html, re.S)
    if not m:
        raise ValueError('Could not locate `const STAGES = [...]` in index.html')

    body = m.group(1)
    stage_blocks: List[str] = []
    depth = 0
    in_str: Optional[str] = None
    escaped = False
    block_start = -1

    for i, ch in enumerate(body):
        if in_str is not None:
            if escaped:
                escaped = False
            elif ch == '\\':
                escaped = True
            elif ch == in_str:
                in_str = None
            continue
        if ch in ("'", '"', '`'):
            in_str = ch
        elif ch == '{':
            if depth == 0:
                block_start = i
            depth += 1
        elif ch == '}':
            depth -= 1
            if depth == 0 and block_start >= 0:
                stage_blocks.append(body[block_start:i + 1])
                block_start = -1

    chapters: List[Tuple[str, int, int]] = []
    cm = re.search(r'const CHAPTER_DEFS\s*=\s*\[(.*?)\n\];', html, re.S)
    if cm:
        for ch_m in re.finditer(
            r"label:\s*(?:'([^']+)'|\"([^\"]+)\")\s*,\s*start:\s*(\d+)\s*,\s*end:\s*(\d+)",
            cm.group(1),
        ):
            lbl = ch_m.group(1) or ch_m.group(2)
            chapters.append((lbl, int(ch_m.group(3)), int(ch_m.group(4))))

    stages: List[Dict[str, object]] = []
    for idx, blk in enumerate(stage_blocks):
        par_m = re.search(r'\bpar:\s*(\d+)', blk)
        score_m = re.search(r'\bscore:\s*([\d.]+)', blk)
        map_m = re.search(r'\bmap:\s*\[([\s\S]*?)\]', blk)
        if not par_m or not map_m:
            raise ValueError(f'Malformed stage object at index {idx}')
        rows = [a or b for a, b in re.findall(r"'([^']+)'|\"([^\"]+)\"", map_m.group(1))]
        if not rows:
            raise ValueError(f'Empty map rows at stage index {idx}')
        label = f'Stage-{idx + 1}'
        for ch_lbl, st, en in chapters:
            if st <= idx < en:
                label = f'{ch_lbl}-{idx - st + 1}'
                break
        stages.append({
            'index': idx,
            'label': label,
            'par': int(par_m.group(1)),
            'score': float(score_m.group(1)) if score_m else None,
            'map': rows,
        })

    if not stages:
        raise ValueError('Extracted 0 stages from index.html')
    if chapters:
        expected_total = max(en for _, _, en in chapters)
        if len(stages) != expected_total:
            raise ValueError(f'Extracted {len(stages)} stages, but CHAPTER_DEFS expects {expected_total}')

    return stages


def load_existing_stage_keys(index_html_path: str) -> Set[str]:
    if not os.path.exists(index_html_path):
        return set()
    stages = extract_stages_from_index_html(index_html_path)
    return {canonical_map_key(st['map']) for st in stages}  # type: ignore[arg-type]


def parse_puzzles_input(raw: str) -> List[Dict[str, object]]:
    """
    Normalizes supported --file inputs into a non-empty list of dicts with 'map' (List[str])
    and optional metadata ('par', 'gimmicks', 'label', 'date').
    Supported formats:
      - Single JSON object: {"map": ["#####", ...], ...}
      - Wrapped JSON object: {"puzzles": [...]} or {"stages": [...]} or {"items": [...]} or {"daily": [...]}
      - JSON array of puzzle objects: [{"map": [...]}, ...]
      - JSON array of map string-arrays: [["#####", ...], ["######", ...]]
      - Single JSON array of row strings: ["#####", "#@.★#", "#####"]
      - Plain text map rows (one row per line)
    Raises ValueError on invalid or empty input.
    """
    stripped = raw.strip()
    if not stripped:
        raise ValueError('Input file is empty')

    def _validate_rows(obj: object, ctx: str) -> List[str]:
        if not isinstance(obj, list) or not obj or not all(isinstance(r, str) and r for r in obj):
            raise ValueError(f'{ctx}: expected non-empty list of row strings, got {type(obj).__name__}')
        return list(obj)

    if stripped[0] in ('{', '['):
        data = json.loads(stripped)
        if isinstance(data, dict):
            if 'map' in data:
                rows = _validate_rows(data['map'], 'root.map')
                item = dict(data)
                item['map'] = rows
                return [item]
            for wrapper_key in ('puzzles', 'stages', 'items', 'daily'):
                if wrapper_key in data and isinstance(data[wrapper_key], list):
                    data = data[wrapper_key]
                    break
            else:
                raise ValueError('JSON object must contain "map" or a list under "puzzles"/"stages"/"items"/"daily"')

        if isinstance(data, list):
            if not data:
                raise ValueError('JSON puzzle array is empty')
            if all(isinstance(x, str) for x in data):
                return [{'map': _validate_rows(data, 'root')}]
            if all(isinstance(x, dict) for x in data):
                out: List[Dict[str, object]] = []
                for idx, entry in enumerate(data):
                    if 'map' not in entry:
                        raise ValueError(f'Item #{idx + 1} missing "map" key')
                    norm = dict(entry)
                    norm['map'] = _validate_rows(entry['map'], f'item[{idx}].map')
                    out.append(norm)
                return out
            if all(isinstance(x, list) for x in data):
                return [{'map': _validate_rows(x, f'item[{idx}]')} for idx, x in enumerate(data)]
            raise ValueError('Unsupported JSON array element types')

        raise ValueError(f'Unsupported JSON root type: {type(data).__name__}')

    rows = []
    for ln in stripped.splitlines():
        cleaned = ln.strip().rstrip(',').strip().strip("',\"")
        if cleaned:
            rows.append(cleaned)
    if not rows:
        raise ValueError('No map lines found in text file')
    return [{'map': rows}]


def strip_redundant_outer_walls(lines: Sequence[str]) -> List[str]:
    """Removes extra all-'#' border layers while keeping the single outer '#' border."""
    g = [list(r) for r in lines]
    while len(g) > 3 and all(c == '#' for c in g[0]) and all(c == '#' for c in g[1]):
        g.pop(0)
    while len(g) > 3 and all(c == '#' for c in g[-1]) and all(c == '#' for c in g[-2]):
        g.pop()
    while len(g[0]) > 3 and all(r[0] == '#' for r in g) and all(r[1] == '#' for r in g):
        for r in g:
            r.pop(0)
    while len(g[0]) > 3 and all(r[-1] == '#' for r in g) and all(r[-2] == '#' for r in g):
        for r in g:
            r.pop()
    return [''.join(r) for r in g]


def fill_unreachable_tiles(lines: Sequence[str]) -> List[str]:
    """Converts interior non-'#' tiles unreachable from '@' (ignoring crates/gimmicks) into '#'."""
    R, C = len(lines), len(lines[0])
    start = None
    for y in range(R):
        for x in range(C):
            if lines[y][x] == '@':
                start = (x, y)
                break
    if not start:
        return list(lines)
    seen = {start}
    q = deque([start])
    while q:
        x, y = q.popleft()
        for dx, dy in DIRS.values():
            nx, ny = x + dx, y + dy
            if 0 <= nx < C and 0 <= ny < R and lines[ny][nx] != '#' and (nx, ny) not in seen:
                seen.add((nx, ny))
                q.append((nx, ny))
    out = []
    for y in range(R):
        row = []
        for x in range(C):
            ch = lines[y][x]
            if ch == '.' and (x, y) not in seen:
                row.append('#')
            else:
                row.append(ch)
        out.append(''.join(row))
    return strip_redundant_outer_walls(out)


def validate_structure(lines: Sequence[str]) -> Tuple[List[str], List[str]]:
    errors: List[str] = []
    warnings: List[str] = []
    if not lines or len(lines) < 3:
        return ['Grid height must be >= 3'], warnings
    C = len(lines[0])
    if C < 3:
        errors.append('Grid width must be >= 3')
    if any(len(r) != C for r in lines):
        errors.append('Grid rows have inconsistent widths')
        return errors, warnings

    R = len(lines)
    if any(c != '#' for c in lines[0]) or any(c != '#' for c in lines[-1]):
        errors.append('Top and bottom borders must be all "#"')
    if any(r[0] != '#' or r[-1] != '#' for r in lines):
        errors.append('Left and right borders must be all "#"')

    # Redundant double outer wall check
    if R > 3 and (all(c == '#' for c in lines[1]) or all(c == '#' for c in lines[-2])):
        warnings.append('Redundant horizontal outer wall layer detected')
    if C > 3 and (all(r[1] == '#' for r in lines) or all(r[-2] == '#' for r in lines)):
        warnings.append('Redundant vertical outer wall layer detected')

    starts = 0
    goals = 0
    start_pos = None
    for y, r in enumerate(lines):
        for x, ch in enumerate(r):
            if ch not in ALLOWED_CHARS:
                errors.append(f'Invalid character {ch!r} at ({x},{y})')
            if ch == '@':
                starts += 1
                start_pos = (x, y)
            elif ch == '★':
                goals += 1
    if starts != 1:
        errors.append(f'Expected exactly 1 "@", found {starts}')
    if goals != 1:
        errors.append(f'Expected exactly 1 "★", found {goals}')

    if start_pos and not errors:
        seen = {start_pos}
        q = deque([start_pos])
        while q:
            x, y = q.popleft()
            for dx, dy in DIRS.values():
                nx, ny = x + dx, y + dy
                if 0 <= nx < C and 0 <= ny < R and lines[ny][nx] != '#' and (nx, ny) not in seen:
                    seen.add((nx, ny))
                    q.append((nx, ny))
        for y in range(1, R - 1):
            for x in range(1, C - 1):
                ch = lines[y][x]
                if ch != '#' and (x, y) not in seen:
                    if ch in GIMMICK_CHARS or ch == '★':
                        errors.append(f'Unreachable {ch} at ({x},{y})')
                    else:
                        warnings.append(f'Unreachable floor "." at ({x},{y})')
    return errors, warnings


# 탐색 상태에는 위치 외에 충전·상자·소모 기믹을 포함한다. 같은 칸도 다른 상태일 수 있다.
# ban_* 제약은 의도한 준비 행동을 금지한 별도 탐색으로 우회 가능성을 검사하기 위한 것이다.
def solve_bfs(
    lines: Sequence[str],
    max_states: int = 250000,
    ban_push_pre: bool = False,
    ban_break_pre: bool = False,
    ban_rot_pre: bool = False,
    ban_all_prep_pre: bool = False,
    start_at_pos: Optional[Tuple[int, int]] = None,
    consume_reset_at: Optional[Tuple[int, int]] = None,
) -> SolveResult:
    """
    Exact BFS solver matching index.html stepState.
    Never conflates LIMIT with UNSOLVABLE.
    """
    R, C = len(lines), len(lines[0])
    crates: List[Tuple[int, int, bool]] = []
    cracks: List[Tuple[int, int]] = []
    rots: List[Tuple[int, int]] = []
    rsts: List[Tuple[int, int]] = []
    res_t: Set[Tuple[int, int]] = set()
    neg_t: Set[Tuple[int, int]] = set()
    start = goal = None

    for y in range(R):
        row = lines[y]
        for x in range(C):
            ch = row[x]
            if ch == '@':
                start = (x, y)
            elif ch == '★':
                goal = (x, y)
            elif ch == '□':
                crates.append((x, y, False))
            elif ch == '■':
                crates.append((x, y, True))
            elif ch == '▤':
                cracks.append((x, y))
            elif ch == '↻':
                rots.append((x, y))
            elif ch == '◇':
                rsts.append((x, y))
            elif ch == '⬚':
                res_t.add((x, y))
            elif ch == '◌':
                neg_t.add((x, y))

    if start_at_pos is not None:
        start = start_at_pos
    if consume_reset_at is not None and consume_reset_at in rsts:
        rsts.remove(consume_reset_at)

    if start is None or goal is None:
        return SolveResult(UNSOLVABLE, None, None, 0)

    has_special_floors = bool(res_t or neg_t)

    def sb(ax: int, ay: int, bx: int, by: int, mdir: str, locks: Tuple[bool, bool, bool, bool], reb: bool) -> bool:
        if lines[by][bx] == '#':
            return True
        if not has_special_floors:
            return False
        if (bx, by) in neg_t and not reb:
            return True
        idx_map = {'U': 0, 'D': 1, 'L': 2, 'R': 3}
        if (ax, ay) in res_t and locks[idx_map[mdir]]:
            return True
        if (bx, by) in res_t and locks[idx_map[OPP[mdir]]]:
            return True
        return False

    init_reset_used = consume_reset_at is not None
    init = (
        start[0], start[1],
        tuple(sorted(crates)),
        tuple(sorted(cracks)),
        tuple(sorted(rots)),
        tuple(sorted(rsts)),
        False, False, False, False,
        init_reset_used,
    )
    q = deque([init])
    parent: Dict[tuple, Tuple[Optional[tuple], str]] = {init: (None, '')}

    while q:
        cur = q.popleft()
        px, py, cs, cks, rts, rs, u, d, l, r, reset_used = cur
        if (px, py) == goal:
            # Reconstruct path
            rev: List[str] = []
            node: Optional[tuple] = cur
            while node is not None:
                pnode, move_k = parent[node]
                if move_k:
                    rev.append(move_k)
                node = pnode
            path = ''.join(reversed(rev))
            return SolveResult(SOLVED, len(path), path, len(parent))

        if max_states and len(parent) >= max_states:
            return SolveResult(LIMIT, None, None, len(parent))

        locks_tuple = (u, d, l, r)
        cset = {(cx, cy): hv for cx, cy, hv in cs} if cs else {}
        kset = set(cks) if cks else set()
        rset = set(rts) if rts else set()
        rsset = set(rs) if rs else set()

        for ki, k in enumerate(ORDER):
            was = locks_tuple[ki]
            m = OPP[k] if was else k
            dx, dy = DIRS[m]
            nx, ny = px + dx, py + dy

            blk = False
            shattered = False
            pushed = False

            ncs = None
            nks = None

            if sb(px, py, nx, ny, m, locks_tuple, was):
                blk = True
            elif (nx, ny) in kset:
                blk = True
                shattered = True
                nks = set(kset)
                nks.remove((nx, ny))
            elif (nx, ny) in cset:
                hv = cset[(nx, ny)]
                bx, by = nx + dx, ny + dy
                if (hv and not was) or (bx, by) in cset or (bx, by) in kset or sb(nx, ny, bx, by, m, locks_tuple, was):
                    blk = True
                else:
                    ncs = dict(cset)
                    del ncs[(nx, ny)]
                    ncs[(bx, by)] = hv
                    pushed = True

            if blk:
                nx, ny = px, py

            nu, nd, nl, nr = u, d, l, r
            if ki == 0:
                nu = not was
            elif ki == 1:
                nd = not was
            elif ki == 2:
                nl = not was
            else:
                nr = not was

            rotated = False
            nrts = rts
            if not blk and (nx, ny) in rset:
                tmp_r = set(rset)
                tmp_r.remove((nx, ny))
                nrts = tuple(sorted(tmp_r))
                # Clockwise: U<-L, R<-U, D<-R, L<-D
                nu, nr, nd, nl = nl, nu, nr, nd
                rotated = True

            next_reset_used = reset_used
            nrss = rs
            if not blk and (nx, ny) in rsset:
                tmp_rs = set(rsset)
                tmp_rs.remove((nx, ny))
                nrss = tuple(sorted(tmp_rs))
                nu = nd = nl = nr = False
                next_reset_used = True

            if not reset_used:
                if ban_all_prep_pre and (pushed or shattered or rotated):
                    continue
                if ban_push_pre and pushed:
                    continue
                if ban_break_pre and shattered:
                    continue
                if ban_rot_pre and rotated:
                    continue

            next_cs = tuple(sorted((cx, cy, hv) for (cx, cy), hv in ncs.items())) if ncs is not None else cs
            next_cks = tuple(sorted(nks)) if nks is not None else cks

            ns = (nx, ny, next_cs, next_cks, nrts, nrss, nu, nd, nl, nr, next_reset_used)
            if ns not in parent:
                parent[ns] = (cur, k)
                q.append(ns)

    return SolveResult(UNSOLVABLE, None, None, len(parent))


# 탐색에서 얻은 입력열을 별도로 재생한다. 재생 성공은 실행 가능성, 최단성은 BFS가 보장한다.
def replay_verify(lines: Sequence[str], path: str) -> bool:
    """Independently replays `path` on `lines` and verifies exact arrival at '★' on the final step."""
    R, C = len(lines), len(lines[0])
    px = py = -1
    goal = None
    crates: Dict[Tuple[int, int], bool] = {}
    cracks: Set[Tuple[int, int]] = set()
    rots: Set[Tuple[int, int]] = set()
    rsts: Set[Tuple[int, int]] = set()
    res_t: Set[Tuple[int, int]] = set()
    neg_t: Set[Tuple[int, int]] = set()

    for y in range(R):
        for x in range(C):
            ch = lines[y][x]
            if ch == '@':
                px, py = x, y
            elif ch == '★':
                goal = (x, y)
            elif ch == '□':
                crates[(x, y)] = False
            elif ch == '■':
                crates[(x, y)] = True
            elif ch == '▤':
                cracks.add((x, y))
            elif ch == '↻':
                rots.add((x, y))
            elif ch == '◇':
                rsts.add((x, y))
            elif ch == '⬚':
                res_t.add((x, y))
            elif ch == '◌':
                neg_t.add((x, y))

    if px < 0 or goal is None:
        return False

    locks = {'U': False, 'D': False, 'L': False, 'R': False}

    def sb(ax: int, ay: int, bx: int, by: int, mdir: str, pre: Dict[str, bool], reb: bool) -> bool:
        if bx < 0 or bx >= C or by < 0 or by >= R or lines[by][bx] == '#':
            return True
        if (bx, by) in neg_t and not reb:
            return True
        if (ax, ay) in res_t and pre[mdir]:
            return True
        if (bx, by) in res_t and pre[OPP[mdir]]:
            return True
        return False

    for step_idx, k in enumerate(path):
        if k not in DIRS:
            return False
        was = locks[k]
        m = OPP[k] if was else k
        dx, dy = DIRS[m]
        nx, ny = px + dx, py + dy
        blk = False
        if sb(px, py, nx, ny, m, locks, was):
            blk = True
        elif (nx, ny) in cracks:
            blk = True
            cracks.remove((nx, ny))
        elif (nx, ny) in crates:
            hv = crates[(nx, ny)]
            bx, by = nx + dx, ny + dy
            if (hv and not was) or (bx, by) in crates or (bx, by) in cracks or sb(nx, ny, bx, by, m, locks, was):
                blk = True
            else:
                del crates[(nx, ny)]
                crates[(bx, by)] = hv
        if not blk:
            px, py = nx, ny
        locks[k] = not was
        if not blk and (px, py) in rots:
            rots.remove((px, py))
            locks = {'U': locks['L'], 'R': locks['U'], 'D': locks['R'], 'L': locks['D']}
        if not blk and (px, py) in rsts:
            rsts.remove((px, py))
            locks = {'U': False, 'D': False, 'L': False, 'R': False}
        if (px, py) == goal and step_idx < len(path) - 1:
            return False

    return (px, py) == goal


def _reachable_crate_push_dirs(lines: Sequence[str], target_pos: Tuple[int, int]) -> Set[str]:
    """
    Returns all directions in which the crate at `target_pos` can be pushed from the initial state
    without pushing any other crate first. Used to detect 0-face wedged crates and 1-face wall-substitute crates.
    """
    R_rows, C_cols = len(lines), len(lines[0])
    px = py = -1
    crates: Dict[Tuple[int, int], bool] = {}
    cracks: List[Tuple[int, int]] = []
    rots: List[Tuple[int, int]] = []
    rsts: List[Tuple[int, int]] = []
    res_t: Set[Tuple[int, int]] = set()
    neg_t: Set[Tuple[int, int]] = set()
    for y in range(R_rows):
        for x in range(C_cols):
            ch = lines[y][x]
            if ch == '@':
                px, py = x, y
            elif ch == '□':
                crates[(x, y)] = False
            elif ch == '■':
                crates[(x, y)] = True
            elif ch == '▤':
                cracks.append((x, y))
            elif ch == '↻':
                rots.append((x, y))
            elif ch == '◇':
                rsts.append((x, y))
            elif ch == '⬚':
                res_t.add((x, y))
            elif ch == '◌':
                neg_t.add((x, y))
    if px < 0:
        return set()

    bit = {'U': 1, 'D': 2, 'L': 4, 'R': 8}
    rot_map = [0] * 16
    for m in range(16):
        u, d, l, r = (m & 1) > 0, (m & 2) > 0, (m & 4) > 0, (m & 8) > 0
        rot_map[m] = (l * 1) | (r * 2) | (d * 4) | (u * 8)

    def sb(ax: int, ay: int, bx: int, by: int, mdir: str, lm: int, reb: bool) -> bool:
        if bx < 0 or bx >= C_cols or by < 0 or by >= R_rows or lines[by][bx] == '#':
            return True
        if (bx, by) in neg_t and not reb:
            return True
        if (ax, ay) in res_t and (lm & bit[mdir]):
            return True
        if (bx, by) in res_t and (lm & bit[OPP[mdir]]):
            return True
        return False

    start = (px, py, 0, tuple(sorted(cracks)), tuple(sorted(rots)), tuple(sorted(rsts)))
    vis = {start}
    q = deque([start])
    pdirs: Set[str] = set()
    while q:
        cpx, cpy, lm, c_cks, c_rts, c_rsts = q.popleft()
        for k in ORDER:
            was = bool(lm & bit[k])
            m = OPP[k] if was else k
            dx, dy = DIRS[m]
            nx, ny = cpx + dx, cpy + dy
            blk = False
            ncks = c_cks
            if sb(cpx, cpy, nx, ny, m, lm, was):
                blk = True
            elif (nx, ny) in c_cks:
                blk = True
                ncks = tuple(pt for pt in c_cks if pt != (nx, ny))
            elif (nx, ny) in crates:
                hv = crates[(nx, ny)]
                bx, by = nx + dx, ny + dy
                can_push = not ((hv and not was) or (bx, by) in crates or (bx, by) in c_cks or sb(nx, ny, bx, by, m, lm, was))
                if can_push:
                    if (nx, ny) == target_pos:
                        pdirs.add(m)
                        if len(pdirs) == 4:
                            return pdirs
                    continue
                blk = True
            npx, npy = (cpx, cpy) if blk else (nx, ny)
            nlm = lm ^ bit[k]
            nrts, nrsts = c_rts, c_rsts
            if not blk:
                if (npx, npy) in c_rts:
                    nrts = tuple(pt for pt in c_rts if pt != (npx, npy))
                    nlm = rot_map[nlm]
                if (npx, npy) in c_rsts:
                    nrsts = tuple(pt for pt in c_rsts if pt != (npx, npy))
                    nlm = 0
            nxt = (npx, npy, nlm, ncks, nrts, nrsts)
            if nxt not in vis:
                vis.add(nxt)
                q.append(nxt)
    return pdirs


# 이전 점수식의 호환용 구현. 현재 주 점수식은 difficulty_2axis.score_two_axes다.
def score_map_exact(lines: Sequence[str], max_full_states: int = 60000) -> Optional[Dict[str, float]]:
    """
    Gimmick-agnostic 3-axis cognitive difficulty score:
      1. Action chunks (`chunked_moves`): merges straight continuous walks AND immediate wall-charge rebounds (`KK`) into 1 chunk.
      2. Planning & non-trivial wall use: chunk-level charge hold + remote wall-charges + intentional wall-discharges, gated by state-space size.
      3. Search width & deadlock hazard: log2(solvable_states) + deadlock state ratio + optimal-path fatal slip rate.
    """
    from collections import defaultdict
    R_rows, C_cols = len(lines), len(lines[0])
    px = py = -1
    goal = None
    init_crates, init_cracks, init_rots, init_rsts = [], [], [], []
    res_t, neg_t = set(), set()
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
            elif ch == '⬚':
                res_t.add((x, y))
            elif ch == '◌':
                neg_t.add((x, y))
    if px < 0 or goal is None:
        return None

    init_crates.sort()
    init_cracks.sort()
    init_rots.sort()
    init_rsts.sort()

    bit = {'U': 1, 'D': 2, 'L': 4, 'R': 8}
    rot_map = [0] * 16
    for m in range(16):
        u, d, l, r = (m & 1) > 0, (m & 2) > 0, (m & 4) > 0, (m & 8) > 0
        rot_map[m] = (l * 1) | (r * 2) | (d * 4) | (u * 8)

    def sb(ax: int, ay: int, bx: int, by: int, mdir: str, lm: int, reb: bool) -> bool:
        if bx < 0 or bx >= C_cols or by < 0 or by >= R_rows or lines[by][bx] == '#':
            return True
        if (bx, by) in neg_t and not reb:
            return True
        if (ax, ay) in res_t and (lm & bit[mdir]):
            return True
        if (bx, by) in res_t and (lm & bit[OPP[mdir]]):
            return True
        return False

    start_state = (px, py, 0, tuple(init_crates), tuple(init_cracks), tuple(init_rots), tuple(init_rsts))
    dist = {start_state: 0}
    adj = defaultdict(list)
    rev_adj = defaultdict(list)
    q = deque([start_state])
    par: Optional[int] = None
    all_goals = []
    opt_goals = []

    while q:
        st = q.popleft()
        d = dist[st]
        if par is not None and d >= par and len(dist) >= max_full_states:
            continue
        cpx, cpy, lmask, crs, cks, rts, rsts = st
        if (cpx, cpy) == goal:
            continue

        for k in ORDER:
            was = bool(lmask & bit[k])
            m = OPP[k] if was else k
            dx, dy = DIRS[m]
            nx, ny = cpx + dx, cpy + dy
            blk = False
            shat = False
            inter = False
            ncrs, ncks = crs, cks

            if sb(cpx, cpy, nx, ny, m, lmask, was):
                blk = True
            elif (nx, ny) in cks:
                blk = True
                shat = True
                inter = True
                ncks = tuple(pt for pt in cks if pt != (nx, ny))
            else:
                cr_idx = next((i for i, c in enumerate(crs) if c[0] == nx and c[1] == ny), -1)
                if cr_idx != -1:
                    hv = crs[cr_idx][2]
                    bx, by = nx + dx, ny + dy
                    if (hv and not was) or any(c[0] == bx and c[1] == by for c in crs) or (bx, by) in cks or sb(nx, ny, bx, by, m, lmask, was):
                        blk = True
                    else:
                        lst = list(crs)
                        lst[cr_idx] = (bx, by, hv)
                        lst.sort()
                        ncrs = tuple(lst)
                        inter = True

            pure_bump = blk and (not shat)
            npx, npy = (cpx, cpy) if blk else (nx, ny)
            nlmask = lmask ^ bit[k]
            nrts, nrsts = rts, rsts
            if not blk:
                if (npx, npy) in rts:
                    nrts = tuple(pt for pt in rts if pt != (npx, npy))
                    nlmask = rot_map[nlmask]
                    inter = True
                if (npx, npy) in rsts:
                    nrsts = tuple(pt for pt in rsts if pt != (npx, npy))
                    nlmask = 0
                    inter = True

            nxt = (npx, npy, nlmask, ncrs, ncks, nrts, nrsts)
            adj[st].append((nxt, k, m, inter, pure_bump, was))
            rev_adj[nxt].append(st)

            if nxt not in dist:
                if par is not None and len(dist) >= max_full_states:
                    continue
                if len(dist) >= 2500000:
                    return None
                nd = d + 1
                dist[nxt] = nd
                if (npx, npy) == goal:
                    all_goals.append(nxt)
                    if par is None:
                        par = nd
                    if nd == par:
                        opt_goals.append(nxt)
                else:
                    if par is None or nd < par or len(dist) < max_full_states:
                        q.append(nxt)
            else:
                if (npx, npy) == goal and dist[nxt] == d + 1 and dist[nxt] == par and nxt not in opt_goals:
                    opt_goals.append(nxt)

    if par is None or not opt_goals:
        return None

    solvable = set(all_goals)
    bq = deque(all_goals)
    while bq:
        v = bq.popleft()
        for u in rev_adj[v]:
            if u not in solvable:
                solvable.add(u)
                bq.append(u)

    total_states = len(dist)
    solvable_states = len(solvable)
    dead_ratio = (total_states - solvable_states) / total_states if total_states else 0.0

    on_opt = set(opt_goals)
    obq = deque(opt_goals)
    opt_edges = defaultdict(list)
    while obq:
        v = obq.popleft()
        for u in rev_adj[v]:
            if dist[u] + 1 == dist[v]:
                for edge in adj[u]:
                    if edge[0] == v:
                        opt_edges[u].append(edge)
                if u not in on_opt:
                    on_opt.add(u)
                    obq.append(u)

    opt_non_goal = [u for u in on_opt if dist[u] < par]
    fatal_cnt = sum(1 for u in opt_non_goal for edge in adj[u] if edge[0] not in solvable)
    fatal_opt_rate = fatal_cnt / (len(opt_non_goal) * 4) if opt_non_goal else 0.0

    layers = defaultdict(list)
    for u in on_opt:
        layers[dist[u]].append(u)

    dp_chunks = defaultdict(lambda: defaultdict(lambda: math.inf))
    dp_chunks[start_state][('NONE', '')] = 0
    for d in range(par):
        for u in layers[d]:
            for ctx, c_val in dp_chunks[u].items():
                ctx_type, ctx_arg = ctx
                for v, k, m, inter, pure_bump, was in opt_edges[u]:
                    merged = (ctx_type == 'BUMP' and ctx_arg == k and was) or (ctx_type == 'DIR' and ctx_arg == m and not inter and not pure_bump)
                    add = 0 if merged else 1
                    if pure_bump and not was:
                        next_ctx = ('BUMP', k)
                    elif not inter and not pure_bump:
                        next_ctx = ('DIR', m)
                    else:
                        next_ctx = ('NONE', '')
                    if c_val + add < dp_chunks[v][next_ctx]:
                        dp_chunks[v][next_ctx] = c_val + add

    chunked_moves = int(min(val for g in opt_goals for val in dp_chunks[g].values()))

    path_edges = []
    cur = start_state
    for _ in range(par):
        edges = sorted(opt_edges[cur], key=lambda e: ORDER.index(e[1]))
        e = edges[0]
        path_edges.append((cur, e))
        cur = e[0]

    chunk_idx_at = []
    cur_chunk = 0
    prev_ctx = ('NONE', '')
    for u, (v, k, m, inter, pure_bump, was) in path_edges:
        merged = (prev_ctx == ('BUMP', k) and was) or (prev_ctx == ('DIR', m) and not inter and not pure_bump)
        if not merged:
            cur_chunk += 1
        chunk_idx_at.append(cur_chunk)
        if pure_bump and not was:
            prev_ctx = ('BUMP', k)
        elif not inter and not pure_bump:
            prev_ctx = ('DIR', m)
        else:
            prev_ctx = ('NONE', '')

    born: Dict[str, Optional[Tuple[int, int, bool]]] = {'U': None, 'D': None, 'L': None, 'R': None}
    max_chunk_hold = 0
    tier1_bumps = 0
    tier2_bumps = 0
    for idx, (u, (v, k, m, inter, pure_bump, was)) in enumerate(path_edges):
        c_idx = chunk_idx_at[idx]
        if not was:
            born[k] = (idx + 1, c_idx, pure_bump)
        else:
            if pure_bump:
                tier2_bumps += 1
            if born[k] is not None:
                _, b_cidx, b_bump = born[k]
                ch_hold = c_idx - b_cidx
                if ch_hold > max_chunk_hold:
                    max_chunk_hold = ch_hold
                if b_bump and ch_hold >= 2:
                    tier1_bumps += 1
            born[k] = None
        if len(v[5]) < len(u[5]):
            born = {'U': born['L'], 'R': born['U'], 'D': born['R'], 'L': born['D']}
        if len(v[6]) < len(u[6]):
            born = {'U': None, 'D': None, 'L': None, 'R': None}
    for val in born.values():
        if val is not None and val[2]:
            tier1_bumps += 1

    space_gate = min(1.0, math.log2(max(2, total_states)) / 7.0)
    s_action = 1.2 * chunked_moves
    s_plan = space_gate * (0.7 * max_chunk_hold + 0.9 * tier1_bumps + 1.4 * tier2_bumps)
    s_search = 1.2 * math.log2(max(1, solvable_states)) + 4.5 * dead_ratio + 12.0 * fatal_opt_rate
    clean_score = round((s_action + s_plan + s_search) * 2) / 2

    return {
        'P': int(par),
        'chunks': chunked_moves,
        'max_chunk_hold': max_chunk_hold,
        'tier1_bumps': tier1_bumps,
        'tier2_bumps': tier2_bumps,
        'total_states': total_states,
        'solvable_states': solvable_states,
        'dead_ratio': round(dead_ratio, 4),
        'score': clean_score,
    }


def _replace_cell(lines: Sequence[str], x: int, y: int, ch: str) -> List[str]:
    g = [list(r) for r in lines]
    g[y][x] = ch
    return [''.join(r) for r in g]


def _pass_bypass(res: SolveResult, par: int, mode: str) -> bool:
    """
    Never passes LIMIT!
    - mode == 'unsolvable': requires res.status == UNSOLVABLE
    - mode == 'harder': requires res.status == UNSOLVABLE or (res.status == SOLVED and res.moves > par)
    """
    if res.status == LIMIT:
        return False
    if mode == 'unsolvable':
        return res.status == UNSOLVABLE
    return res.status == UNSOLVABLE or (res.status == SOLVED and res.moves is not None and res.moves > par)


def audit_clean_layout(
    lines: Sequence[str],
    max_empty_culdesacs: int = 1,
    max_interior_wall_ratio: float = 0.30,
    require_multi_dir_crates: bool = True,
    forbid_spawn_plug: bool = True,
    forbid_diag_checker: bool = True,
    max_floating_walls: int = 1,
) -> List[str]:
    """
    Architectural & gameplay quality filter for clean room layouts (used by daily_generator):
      1. `spawn_plug`: player trapped in <= 4 cells gated by a single gimmick tile.
      2. `1_way_rail_crate`: any crate (`□` or `■`) with < 2 reachable push directions from start.
      3. `empty_culdesacs`: > `max_empty_culdesacs` empty '.' 3-wall dead-end pockets.
      4. `cramped_walls`: interior '#' ratio > `max_interior_wall_ratio`.
      5. `diag_checker`: ugly 2x2 diagonal '#' checkerboard (`#./.#` or `.#/#.`).
      6. `floating_walls`: > `max_floating_walls` interior '#' tiles disconnected from outer border walls.
    """
    reasons: List[str] = []
    if not lines or len(lines) < 4 or len(lines[0]) < 4:
        return ['Grid too small for clean layout check']
    H, W = len(lines), len(lines[0])

    if forbid_spawn_plug:
        sx = sy = -1
        for y in range(H):
            for x in range(W):
                if lines[y][x] == '@':
                    sx, sy = x, y
                    break
            if sx >= 0:
                break
        if sx >= 0:
            q_sp: deque[Tuple[int, int]] = deque([(sx, sy)])
            vis_sp = {(sx, sy)}
            adj_g: Set[Tuple[str, int, int]] = set()
            reached_goal = False
            while q_sp:
                x, y = q_sp.popleft()
                if lines[y][x] == '★':
                    reached_goal = True
                for dx, dy in DIRS.values():
                    nx, ny = x + dx, y + dy
                    if not (0 <= nx < W and 0 <= ny < H):
                        continue
                    ch = lines[ny][nx]
                    if ch == '#':
                        continue
                    if ch in GIMMICK_CHARS:
                        adj_g.add((ch, nx, ny))
                        continue
                    if (nx, ny) not in vis_sp:
                        vis_sp.add((nx, ny))
                        q_sp.append((nx, ny))
            if not reached_goal and len(adj_g) <= 1 and len(vis_sp) <= 4:
                plug_ch = next(iter(adj_g))[0] if adj_g else 'none'
                reasons.append(f'Spawn corridor plug ({len(vis_sp)} free cells behind single {plug_ch})')

    warts = 0
    iw = 0
    for y in range(1, H - 1):
        for x in range(1, W - 1):
            ch = lines[y][x]
            if ch == '#':
                iw += 1
            elif ch == '.':
                wa = (
                    (lines[y - 1][x] == '#')
                    + (lines[y + 1][x] == '#')
                    + (lines[y][x - 1] == '#')
                    + (lines[y][x + 1] == '#')
                )
                if wa >= 3:
                    warts += 1
    iarea = max(1, (W - 2) * (H - 2))
    if warts > max_empty_culdesacs:
        reasons.append(f'Too many empty 3-wall cul-de-sacs ({warts} > {max_empty_culdesacs})')
    if (iw / iarea) > max_interior_wall_ratio:
        reasons.append(f'Cramped interior walls ({iw}/{iarea} > {max_interior_wall_ratio:.2f})')

    if forbid_diag_checker:
        for y in range(0, H - 1):
            for x in range(0, W - 1):
                tl = lines[y][x] == '#'
                tr = lines[y][x + 1] == '#'
                bl = lines[y + 1][x] == '#'
                br = lines[y + 1][x + 1] == '#'
                if (tl and br and not tr and not bl) or (tr and bl and not tl and not br):
                    reasons.append(f'Diagonal 2x2 wall checkerboard at ({x},{y})')
                    break
            else:
                continue
            break

    bq: deque[Tuple[int, int]] = deque()
    bvis: Set[Tuple[int, int]] = set()
    for x in range(W):
        for y in (0, H - 1):
            if lines[y][x] == '#' and (x, y) not in bvis:
                bvis.add((x, y))
                bq.append((x, y))
    for y in range(H):
        for x in (0, W - 1):
            if lines[y][x] == '#' and (x, y) not in bvis:
                bvis.add((x, y))
                bq.append((x, y))
    while bq:
        x, y = bq.popleft()
        for dx, dy in DIRS.values():
            nx, ny = x + dx, y + dy
            if 0 <= nx < W and 0 <= ny < H and lines[ny][nx] == '#' and (nx, ny) not in bvis:
                bvis.add((nx, ny))
                bq.append((nx, ny))
    floating = sum(1 for y in range(1, H - 1) for x in range(1, W - 1) if lines[y][x] == '#' and (x, y) not in bvis)
    if floating > max_floating_walls:
        reasons.append(f'Too many floating interior wall tiles ({floating} > {max_floating_walls})')

    if require_multi_dir_crates:
        for y in range(1, H - 1):
            for x in range(1, W - 1):
                if lines[y][x] in ('□', '■'):
                    pdirs = _reachable_crate_push_dirs(lines, (x, y))
                    if len(pdirs) < 2:
                        reasons.append(
                            f'{lines[y][x]} at ({x},{y}) is a 1-way rail/chute crate (reachable push dirs={"".join(sorted(pdirs)) or "NONE"})'
                        )

    return reasons


def verify_puzzle(
    lines: Sequence[str],
    min_moves: int = 1,
    max_moves: int = 999,
    max_states: int = 250000,
    bypass_mode: str = 'unsolvable',
    crack_floor_mode: str = 'harder',
    require_pre_reset_prep: bool = True,
    require_heavy_distinct: bool = True,
    forbid_redundant_border: bool = True,
    enforce_clean_layout: bool = False,
    compute_score: bool = True,
    expected_gimmicks: Optional[Dict[str, int]] = None,
    existing_keys: Optional[Set[str]] = None,
) -> VerifyReport:
    """
    Comprehensive REBOUND puzzle verification:
      1. Structural & border checks
      2. Duplicate check against `existing_keys`
      3. Exact BFS solve + independent replay verification
      4. Per-tile gimmick necessity & role verification (never treating LIMIT as UNSOLVABLE)
      5. Pre-reset preparation & start-at-reset checks when '◇' is present
      6. Two-axis scoring, with the legacy score-map formula as an exception fallback
    """
    reasons: List[str] = []
    warnings: List[str] = []
    checks: Dict[str, str] = {}

    s_errs, s_warns = validate_structure(lines)
    reasons.extend(s_errs)
    warnings.extend(s_warns)
    if forbid_redundant_border:
        for w in s_warns:
            if 'Redundant' in w:
                reasons.append(w)
    if enforce_clean_layout and not reasons:
        reasons.extend(audit_clean_layout(lines))

    gimmick_counts: Dict[str, int] = {}
    positions: Dict[str, List[Tuple[int, int]]] = {ch: [] for ch in GIMMICK_CHARS}
    for y, r in enumerate(lines):
        for x, ch in enumerate(r):
            if ch in GIMMICK_CHARS:
                gimmick_counts[ch] = gimmick_counts.get(ch, 0) + 1
                positions[ch].append((x, y))
    gimmick_types = [ch for ch in GIMMICK_CHARS if gimmick_counts.get(ch, 0) > 0]
    if expected_gimmicks is not None:
        norm_exp = {k: v for k, v in expected_gimmicks.items() if v > 0}
        if gimmick_counts != norm_exp:
            reasons.append(f'Gimmick counts {gimmick_counts} != expected {norm_exp}')

    if reasons:
        return VerifyReport(False, reasons, warnings, None, None, None, 0, gimmick_types, gimmick_counts, None, checks)

    if existing_keys is not None and canonical_map_key(lines) in existing_keys:
        reasons.append('Duplicate of an existing stage (up to symmetry)')
        return VerifyReport(False, reasons, warnings, None, None, None, 0, gimmick_types, gimmick_counts, None, checks)

    base = solve_bfs(lines, max_states=max_states)
    checks['base_solve'] = f'{base.status} ({base.moves})'
    if base.status != SOLVED or base.moves is None or base.path is None:
        reasons.append(f'Base solve failed: {base.status}')
        return VerifyReport(False, reasons, warnings, None, None, None, base.visited, gimmick_types, gimmick_counts, None, checks)

    par = base.moves
    if not (min_moves <= par <= max_moves):
        reasons.append(f'Par {par} outside target range [{min_moves}, {max_moves}]')

    if not replay_verify(lines, base.path):
        reasons.append('Replay verification failed on shortest path!')

    # Stop early on out-of-range par before expensive ablation checks
    if reasons:
        return VerifyReport(
            False, reasons, warnings, par, base.path, format_arrows(base.path),
            base.visited, gimmick_types, gimmick_counts, None, checks,
        )

    # 1. Crate '□' checks (each tile must be needed, pushed, and NOT a 0-face wedged or 1-face automatic wall-substitute crate)
    for idx, (x, y) in enumerate(positions['□'], 1):
        geom_dirs = [
            d for d, (dx, dy) in DIRS.items()
            if lines[y - dy][x - dx] != '#' and lines[y + dy][x + dx] != '#'
        ]
        if not geom_dirs:
            reasons.append(f'□ at ({x},{y}) is corner-wedged with 0 pushable axes')
            continue

        r_dot = solve_bfs(_replace_cell(lines, x, y, '.'), max_states=max_states)
        checks[f'□#{idx}({x},{y})->.'] = f'{r_dot.status} ({r_dot.moves})'
        if not _pass_bypass(r_dot, par, bypass_mode):
            reasons.append(f'□ at ({x},{y}) removable (-> . gives {r_dot.status} {r_dot.moves})')

        r_wall = solve_bfs(_replace_cell(lines, x, y, '#'), max_states=max_states)
        checks[f'□#{idx}({x},{y})->#'] = f'{r_wall.status} ({r_wall.moves})'
        if not _pass_bypass(r_wall, par, bypass_mode):
            reasons.append(f'□ at ({x},{y}) never needs pushing (-> # gives {r_wall.status} {r_wall.moves})')

        reach_dirs = _reachable_crate_push_dirs(lines, (x, y))
        checks[f'□#{idx}({x},{y})_push_faces'] = ''.join(sorted(reach_dirs)) or 'NONE'
        if len(reach_dirs) == 1:
            only_d = next(iter(reach_dirs))
            dx, dy = DIRS[only_d]
            wx, wy = x + dx, y + dy
            if 0 < wx < len(lines[0]) - 1 and 0 < wy < len(lines) - 1 and lines[wy][wx] == '.':
                m_sw = _replace_cell(_replace_cell(lines, x, y, '.'), wx, wy, '#')
                r_sw = solve_bfs(m_sw, max_states=max_states)
                checks[f'□#{idx}({x},{y})->#({wx},{wy})'] = f'{r_sw.status} ({r_sw.moves})'
                if r_sw.status == LIMIT:
                    reasons.append(f'□ at ({x},{y}) shifted-wall check hit LIMIT')
                elif r_sw.status == SOLVED and r_sw.moves == par:
                    reasons.append(
                        f'□ at ({x},{y}) is a 1-face wall substitute (only pushable {only_d} to ({wx},{wy}) where static # gives same par={par})'
                    )

    # 2. Heavy crate '■' checks (needed, pushed via rebound, and not trivially identical to '□' at shorter moves)
    for idx, (x, y) in enumerate(positions['■'], 1):
        r_dot = solve_bfs(_replace_cell(lines, x, y, '.'), max_states=max_states)
        checks[f'■#{idx}({x},{y})->.'] = f'{r_dot.status} ({r_dot.moves})'
        if not _pass_bypass(r_dot, par, bypass_mode):
            reasons.append(f'■ at ({x},{y}) removable (-> . gives {r_dot.status} {r_dot.moves})')

        r_wall = solve_bfs(_replace_cell(lines, x, y, '#'), max_states=max_states)
        checks[f'■#{idx}({x},{y})->#'] = f'{r_wall.status} ({r_wall.moves})'
        if not _pass_bypass(r_wall, par, bypass_mode):
            reasons.append(f'■ at ({x},{y}) never needs rebound-pushing (-> # gives {r_wall.status} {r_wall.moves})')

        r_light = solve_bfs(_replace_cell(lines, x, y, '□'), max_states=max_states)
        checks[f'■#{idx}({x},{y})->□'] = f'{r_light.status} ({r_light.moves})'
        if r_light.status == LIMIT:
            if require_heavy_distinct:
                reasons.append(f'■ at ({x},{y}) -> □ hit LIMIT')
            else:
                warnings.append(f'■ at ({x},{y}) -> □ hit LIMIT')
        elif require_heavy_distinct and r_light.status == SOLVED and r_light.moves == par:
            reasons.append(f'■ at ({x},{y}) behaves identically to □ (par={par} unchanged)')

    # 3. Breakable wall '▤' checks
    if positions['▤']:
        for idx, (x, y) in enumerate(positions['▤'], 1):
            r_wall = solve_bfs(_replace_cell(lines, x, y, '#'), max_states=max_states)
            checks[f'▤#{idx}({x},{y})->#'] = f'{r_wall.status} ({r_wall.moves})'
            if not _pass_bypass(r_wall, par, bypass_mode):
                reasons.append(f'▤ at ({x},{y}) never needs breaking (-> # gives {r_wall.status} {r_wall.moves})')

        # All '▤' -> '.' check: proves breakable walls have genuine bumper/charge/timing role, not mere speedbumps
        all_dot_lines = [r.replace('▤', '.') for r in lines]
        r_all_dot = solve_bfs(all_dot_lines, max_states=max_states)
        checks['all_▤->.'] = f'{r_all_dot.status} ({r_all_dot.moves})'
        if not _pass_bypass(r_all_dot, par, crack_floor_mode):
            reasons.append(f'Replacing all ▤ with "." does not make puzzle harder/unsolvable ({r_all_dot.status} {r_all_dot.moves} vs par {par})')

    # 4. Rotation '↻' checks
    for idx, (x, y) in enumerate(positions['↻'], 1):
        r_dot = solve_bfs(_replace_cell(lines, x, y, '.'), max_states=max_states)
        checks[f'↻#{idx}({x},{y})->.'] = f'{r_dot.status} ({r_dot.moves})'
        if not _pass_bypass(r_dot, par, bypass_mode):
            reasons.append(f'↻ at ({x},{y}) unnecessary (-> . gives {r_dot.status} {r_dot.moves})')

    # 5. Reset '◇' checks
    other_prep = [ch for ch in ('□', '■', '▤', '↻') if gimmick_counts.get(ch, 0) > 0]
    has_board_memory = bool(other_prep) or len(positions['◇']) > 1

    for idx, (x, y) in enumerate(positions['◇'], 1):
        r_dot = solve_bfs(_replace_cell(lines, x, y, '.'), max_states=max_states)
        checks[f'◇#{idx}({x},{y})->.'] = f'{r_dot.status} ({r_dot.moves})'
        if not _pass_bypass(r_dot, par, bypass_mode):
            reasons.append(f'◇ at ({x},{y}) unnecessary (-> . gives {r_dot.status} {r_dot.moves})')

        r_sar = solve_bfs(lines, max_states=max_states, start_at_pos=(x, y), consume_reset_at=(x, y))
        checks[f'start_at_◇#{idx}({x},{y})'] = f'{r_sar.status} ({r_sar.moves})'
        if has_board_memory and require_pre_reset_prep:
            if not _pass_bypass(r_sar, par, 'unsolvable'):
                reasons.append(
                    f'Starting at ◇ ({x},{y}) with 0 charges is solvable ({r_sar.status} {r_sar.moves}) '
                    f'— pre-reset board change is skippable!'
                )
        else:
            # Pure single-◇ puzzle: both @->◇ and ◇->★ legs must be non-trivial (>= 4 moves)
            if r_sar.status == LIMIT:
                reasons.append(f'start_at_◇ ({x},{y}) hit LIMIT')
            elif r_sar.status == SOLVED and r_sar.moves is not None:
                pre_leg = par - r_sar.moves
                if pre_leg < 4 or r_sar.moves < 4:
                    reasons.append(
                        f'Pure ◇ placement is trivial (pre-◇={pre_leg} moves, post-◇={r_sar.moves} moves; need >=4 each)'
                    )

    if positions['◇'] and other_prep and require_pre_reset_prep:
        r_prep = solve_bfs(lines, max_states=max_states, ban_all_prep_pre=True)
        checks['ban_all_prep_pre_◇'] = f'{r_prep.status} ({r_prep.moves})'
        if not _pass_bypass(r_prep, par, bypass_mode):
            reasons.append(
                f'No preparation action ({",".join(other_prep)}) is required before ◇ '
                f'(ban_all_prep_pre gives {r_prep.status} {r_prep.moves})'
            )

    score_detail = None
    if compute_score and len(reasons) == 0:
        try:
            from difficulty_2axis import score_two_axes
            two_ax = score_two_axes(lines, path=base.path, max_full_states=45000)
            if two_ax is not None:
                score_detail = {k: v for k, v in two_ax.items() if k != 'chain'}  # type: ignore[misc]
        except Exception:
            # 호환용 예외 경로: 반환 필드가 2축 점수와 다르므로 소비자는 필드 존재를 확인해야 한다.
            score_detail = score_map_exact(lines)
    if compute_score and len(reasons) == 0 and score_detail is None:
        warnings.append('score_map_exact exceeded node limit')

    return VerifyReport(
        ok=(len(reasons) == 0),
        reasons=reasons,
        warnings=warnings,
        par=par,
        path=base.path,
        formatted_path=format_arrows(base.path),
        visited=base.visited,
        gimmick_types=gimmick_types,
        gimmick_counts=gimmick_counts,
        score_detail=score_detail,
        checks=checks,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description='REBOUND Strict Puzzle Verifier')
    parser.add_argument('--file', type=str, help='JSON or text file containing one or more puzzles')
    parser.add_argument('--audit-stages', action='store_true', help='Audit all campaign stages in index.html')
    parser.add_argument(
        '--audit-mode',
        choices=['core', 'strict'],
        default='strict',
        help='core: structure + par + replay; strict (default): also enforce daily-grade gimmick ablation checks',
    )
    parser.add_argument('--max-states', type=int, default=250000)
    args = parser.parse_args()

    if not args.audit_stages and not args.file:
        parser.print_help(sys.stderr)
        sys.exit(2)

    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
    index_path = os.path.join(repo_root, 'index.html')

    if args.audit_stages:
        try:
            stages = extract_stages_from_index_html(index_path)
        except Exception as exc:
            print(f'ERROR: {exc}', file=sys.stderr)
            sys.exit(1)

        print(f'Auditing {len(stages)} stages from index.html (mode={args.audit_mode}, max_states={args.max_states})...')
        core_ok = 0
        strict_ok = 0
        failures = 0

        for st in stages:
            idx = int(st['index'])  # type: ignore[arg-type]
            label = str(st['label'])
            stored_par = int(st['par'])  # type: ignore[arg-type]
            rows = st['map']  # type: ignore[assignment]

            if args.audit_mode == 'core':
                s_errs, _ = validate_structure(rows)  # type: ignore[arg-type]
                res = solve_bfs(rows, max_states=args.max_states)  # type: ignore[arg-type]
                reasons: List[str] = list(s_errs)
                if res.status != SOLVED or res.moves is None or res.path is None:
                    reasons.append(f'Solve status={res.status} (visited={res.visited})')
                else:
                    if res.moves != stored_par:
                        reasons.append(f'Solved par={res.moves} != stored par={stored_par}')
                    if not replay_verify(rows, res.path):  # type: ignore[arg-type]
                        reasons.append('Replay verification failed')
                if not reasons:
                    core_ok += 1
                else:
                    failures += 1
                    print(f'  [FAIL] #{idx + 1:02d} {label} (stored par={stored_par}): {reasons}')
            else:
                rep = verify_puzzle(rows, max_states=args.max_states, require_pre_reset_prep=True, compute_score=False)  # type: ignore[arg-type]
                par_mismatch = (rep.par is not None and rep.par != stored_par)
                all_reasons = list(rep.reasons)
                if par_mismatch:
                    all_reasons.insert(0, f'Solved par={rep.par} != stored par={stored_par}')
                if rep.ok and not par_mismatch:
                    strict_ok += 1
                else:
                    failures += 1
                    print(f'  [FAIL] #{idx + 1:02d} {label} (stored par={stored_par}, solved={rep.par}): {all_reasons}')

        passed = core_ok if args.audit_mode == 'core' else strict_ok
        print(f'Audit complete ({args.audit_mode}): {passed}/{len(stages)} passed ({failures} failed).')
        if failures > 0:
            sys.exit(1)
        return

    if args.file:
        if not os.path.exists(args.file):
            print(f'ERROR: File not found: {args.file}', file=sys.stderr)
            sys.exit(1)
        with open(args.file, 'r', encoding='utf-8') as f:
            raw = f.read()
        try:
            items = parse_puzzles_input(raw)
        except Exception as exc:
            print(f'ERROR parsing {args.file}: {exc}', file=sys.stderr)
            sys.exit(1)

        single_plain = (len(items) == 1 and not raw.lstrip().startswith('['))
        failures = 0
        for i, item in enumerate(items):
            rows = item['map']  # type: ignore[assignment]
            exp_gim = item.get('gimmicks') if isinstance(item.get('gimmicks'), dict) else None
            rep = verify_puzzle(rows, max_states=args.max_states, expected_gimmicks=exp_gim)  # type: ignore[arg-type]
            reasons = list(rep.reasons)
            if 'par' in item and item['par'] is not None and rep.par != item['par']:
                reasons.append(f"Stored par={item['par']} != verified par={rep.par}")
            ok = rep.ok and len(reasons) == 0
            if not ok:
                failures += 1
            if single_plain and len(items) == 1 and not raw.lstrip().startswith('{'):
                out_dict = asdict(rep)
                out_dict['ok'] = ok
                out_dict['reasons'] = reasons
                print(json.dumps(out_dict, ensure_ascii=False, indent=2))
            else:
                tag = item.get('date') or item.get('label') or f'#{i + 1}'
                print(f'{tag}: ok={ok} par={rep.par} score={rep.score_detail} reasons={reasons}')

        if failures > 0:
            sys.exit(1)


if __name__ == '__main__':
    main()
