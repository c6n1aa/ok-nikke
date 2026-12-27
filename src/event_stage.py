from __future__ import annotations

import logging
import math
import re
import unicodedata
from dataclasses import dataclass

from ok.feature.Box import Box

from src import ocr_scale

logger = logging.getLogger(__name__)

ALLOWED_IDS = tuple(f"1-{i:02d}" for i in range(1, 17))

MIN_SCORE = 0.6
ROW_PITCH_AT_REF = 120
PITCH_CLUSTER_RATIO = 0.4
PITCH_GAP_RATIO = 1.5
DUP_ROW_RATIO = 0.4
GRID_GAP_TOLERANCE = 1.0
STAGE_ANCHOR_KEYWORDS = ("event",)
STAGE_MAX_KEYWORD_DISTANCE = 2
OCR_TILE_OVERLAP_RATIO = 1.0
OCR_TILE_ROWS = 6

UNIFORM_MAX_BANDS = 16
BAND_HEIGHT_STEP = 32

SOURCE_NUMBER = "number"
SOURCE_SEQUENCE = "sequence"

_CONFUSABLE = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "|": "1", "B": "8"})
_SEPARATOR = re.compile(r"\s*[-‐‑–—−=._]\s*")
_PARTIAL_ID = re.compile(r"^(?:event\s*)?1\s*-\s*(?:event)?$", re.I)
_LIST_HEADER = re.compile(r"^(?:s?t)?age\s*list$|加成獎勵|加成奖励", re.I)
_ID_BODY = re.compile(r"^(?P<body>(?:0?1-\d{1,2})|(?:1\d{2})|(?:\d{1,2}))$")
_DIGIT_SEGMENT = re.compile(r"\d[\d-]*\d|\d")
_CJK_CHAR = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")


@dataclass(frozen=True)
class Block:
    text: str
    score: float
    x1: int
    y1: int
    x2: int
    y2: int

    @classmethod
    def from_dict(cls, data):
        x1, y1, x2, y2 = data["bbox"]
        return cls(text=str(data["text"]), score=float(data.get("score", 1.0)),
                   x1=int(x1), y1=int(y1), x2=int(x2), y2=int(y2))

    @property
    def center_x(self):
        return (self.x1 + self.x2) / 2

    @property
    def center_y(self):
        return (self.y1 + self.y2) / 2


@dataclass(frozen=True)
class StageRef:
    stage_id: str | None
    box: tuple
    source: str


def stage_id_candidates(text, allowed=ALLOWED_IDS):
    text = unicodedata.normalize("NFKC", text).strip()
    if not any(char.isdecimal() for char in text) or "/" in text:
        return []
    text = _SEPARATOR.sub("-", text)
    text = re.sub(r"(?<=1-)0?[Ss]\b", "05", text)
    if re.search(r"-\d{1,2}-$", text) or _PARTIAL_ID.fullmatch(text):
        return []
    normalized = re.sub(r"(?<![A-Za-z])[OoIlB|]+(?![A-Za-z])",
                        lambda match: match[0].translate(_CONFUSABLE), text).upper()
    segments = list(_DIGIT_SEGMENT.finditer(normalized))
    if len(segments) != 1:
        return []
    match = segments[0]
    body = match.group()
    if "-" not in body:
        before, after = normalized[:match.start()], normalized[match.end():]
        if _CJK_CHAR.search(before[-1:] + after[:1]):
            return []
        word = re.search(r"[A-Z]+$", before.rstrip())
        if word is not None and len(word.group()) > 1 and word.group() not in ("ROUND", "EVENT"):
            return []
        if after[:1].isalpha() or after.startswith("-"):
            return []
    id_match = _ID_BODY.match(body)
    if not id_match:
        return []
    body = id_match.group("body")
    if body.startswith("01-"):
        body = body[1:]
    if body.startswith("1-") and len(body) > 2:
        indexes = [int(body[2:])]
    elif body.startswith("1") and len(body) == 3:
        indexes = [int(body[1:])]
    elif body.startswith("1") and len(body) == 2:
        indexes = [int(body), int(body[1:])]
    else:
        indexes = [int(body)]
    candidates = (f"1-{index:02d}" for index in indexes)
    return [candidate for candidate in candidates if candidate in allowed]


def count_numbers(blocks, allowed=ALLOWED_IDS):
    return sum(1 for block in _as_blocks(blocks) if stage_id_candidates(block.text, allowed))


def _as_blocks(blocks):
    return [block if isinstance(block, Block) else Block.from_dict(block) for block in blocks]


def stage_edit_distance(first, second):
    if first == second:
        return 0
    if not first or not second:
        return len(first) or len(second)
    previous = list(range(len(second) + 1))
    for i, char_a in enumerate(first, start=1):
        current = [i]
        for j, char_b in enumerate(second, start=1):
            cost = 0 if char_a == char_b else 1
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost))
        previous = current
    return previous[-1]


def _stage_fuzzy_contains(text, keyword, max_distance=STAGE_MAX_KEYWORD_DISTANCE):
    text = text.lower()
    keyword = keyword.lower()
    if keyword in text:
        return True
    window = len(keyword)
    for start in range(len(text) - window + 1):
        if stage_edit_distance(text[start:start + window], keyword) <= max_distance:
            return True
    return False


def is_stage_anchor(text, min_fragment=3):
    keyword = STAGE_ANCHOR_KEYWORDS[0]
    if _stage_fuzzy_contains(text, keyword, max_distance=1):
        return True
    fragment = text.strip().lower()
    if len(fragment) < min_fragment or len(fragment) >= len(keyword):
        return False
    return any(stage_edit_distance(fragment, keyword[start:start + len(fragment)]) <= 1
               for start in range(len(keyword) - len(fragment) + 1))


def row_pitch_fallback(scale=1.0):
    return ROW_PITCH_AT_REF * (scale if scale and scale > 0 else 1.0)


def ocr_tile_overlap(scale=1.0):
    return int(row_pitch_fallback(scale) * OCR_TILE_OVERLAP_RATIO)


def ocr_tiles(x, y, width, height, overlap, scale=1.0, rows=OCR_TILE_ROWS, limit=ocr_scale.TILE_LIMIT):
    tile = min(limit, max(1, round(row_pitch_fallback(scale) * rows)))
    starts = _axis_starts(y, height, tile, overlap)
    if width <= limit:
        return [(x, start, width, min(tile, y + height - start)) for start in starts]
    columns = _axis_starts(x, width, limit, overlap)
    return [(column, start, min(limit, x + width - column), min(tile, y + height - start))
            for start in starts for column in columns]


def _axis_starts(start, size, chunk, overlap):
    if size <= chunk:
        return [start]
    step = chunk - min(overlap, chunk // 2)
    starts = []
    position = start
    while position < start + size:
        starts.append(position)
        if position + chunk >= start + size:
            break
        position += step
    return starts


def list_strip(list_box, frame_height):
    if not frame_height or frame_height <= 0:
        return list_box
    return Box(list_box.x, 0, list_box.width, frame_height,
               confidence=list_box.confidence, name=list_box.name)


def _median_gap(gaps):
    gaps = sorted(gaps)
    groups = ([gap for gap in gaps if low <= gap <= low * PITCH_GAP_RATIO] for low in gaps)
    regular = max(groups, key=len)
    return regular[len(regular) // 2]


def anchor_pitch(anchors, scale):
    centers = sorted(block.center_y for block in anchors)
    gaps = [b - a for a, b in zip(centers, centers[1:], strict=False) if b - a > 1]
    if not gaps:
        fallback = row_pitch_fallback(scale)
        logger.debug(f"行距兜底：锚点 {len(anchors)} 个测不出间距，用 {fallback:.0f}px")
        return fallback
    pitch = _median_gap(gaps)
    logger.debug(f"行距估计：锚点间距 {[round(gap) for gap in gaps]} -> {pitch:.0f}px")
    return pitch


def band_height(pitch):
    return max(BAND_HEIGHT_STEP,
               int(math.ceil(max(1.0, float(pitch)) / BAND_HEIGHT_STEP)) * BAND_HEIGHT_STEP)


def band_box(list_box, center_y, pitch, frame_height):
    height = band_height(pitch)
    y = int(round(center_y - height / 2))
    frame_height = frame_height or 0
    if frame_height > 0 and y + height > frame_height:
        y = max(0, frame_height - height)
    if y < 0:
        y = 0
    return Box(list_box.x, y, list_box.width, height)


def anchor_bands(anchors, list_box, frame_height, scale):
    pitch = anchor_pitch(anchors, scale)
    centers = sorted(block.center_y for block in anchors)
    bands = []
    for index, center in enumerate(centers):
        bands.append(band_box(list_box, center, pitch, frame_height))
        if index + 1 < len(centers):
            gap = centers[index + 1] - center
            if gap > pitch * PITCH_GAP_RATIO:
                bands.append(band_box(list_box, (center + centers[index + 1]) / 2, pitch, frame_height))
    logger.debug(f"锚点切片：{len(centers)} 个锚点、行距 {pitch:.0f}px -> {len(bands)} 条窄带")
    return bands


def uniform_bands(list_box, frame_height, scale):
    pitch = row_pitch_fallback(scale)
    bands = []
    center = list_box.y + pitch / 2
    while center < list_box.y + list_box.height and len(bands) < UNIFORM_MAX_BANDS:
        bands.append(band_box(list_box, center, pitch, frame_height))
        center += pitch
    logger.debug(f"均匀切片：行距 {pitch:.0f}px -> {len(bands)} 条窄带（列表区高 {list_box.height}px）")
    return bands


def _estimate_pitch(number_blocks, scale):
    fallback = row_pitch_fallback(scale)
    centers = sorted(block.center_y for block in number_blocks)
    tolerance = fallback * PITCH_CLUSTER_RATIO
    lines = []
    for center in centers:
        if lines and center - lines[-1][-1] <= tolerance:
            lines[-1].append(center)
        else:
            lines.append([center])
    line_centers = [sum(line) / len(line) for line in lines]
    gaps = [b - a for a, b in zip(line_centers, line_centers[1:], strict=False) if b - a > 1]
    if len(gaps) < 2:
        return fallback, False
    pitch = _median_gap(gaps)
    text_height = sorted(block.y2 - block.y1 for block in number_blocks)[len(number_blocks) // 2]
    if pitch < text_height:
        logger.debug(f"行距估计：{pitch:.0f}px 比编号块行高 {text_height}px 还小，回退兜底 {fallback:.0f}px")
        return fallback, False
    logger.debug(f"行距估计：采用本页中位数 {pitch:.0f}px（间距 {[round(gap) for gap in gaps]}，兜底 {fallback:.0f}px）")
    return pitch, True


def row_pitch(blocks, scale=1.0):
    number_blocks = [block for block in _list_content(_as_blocks(blocks)) if block.score >= MIN_SCORE
                     and (stage_id_candidates(block.text) or _PARTIAL_ID.fullmatch(block.text.strip()))]
    return _estimate_pitch(number_blocks, scale)[0]


def _number_row_box(block, pitch, list_box, center_y):
    pad = block.y2 - block.y1
    x1, x2 = block.x1 - pad, block.x2 + pad
    if list_box is not None:
        x1 = max(list_box[0], x1)
        x2 = min(list_box[0] + list_box[2], x2)
    return (int(x1), int(center_y - pitch / 2), int(x2), int(center_y + pitch / 2))


def _select_sequence(numbers, pitch, measured):
    bands = []
    for block in sorted(numbers, key=lambda b: b.center_y):
        if not bands or block.center_y - bands[-1][0].center_y > pitch * DUP_ROW_RATIO:
            bands.append([])
        bands[-1].append(block)
    paths: dict[tuple[Block, int], tuple[int, float, int, float, tuple]] = {}
    for block in (b for band in bands for b in sorted(band, key=numbers.get)):
        explicit = int("-" in _SEPARATOR.sub("-", block.text).strip("- "))
        for index in numbers[block]:
            best = (1, 0.0, explicit, block.score, ((block, index),))
            for (prev, last), score in paths.items():
                if last >= index:
                    continue
                gap = max(0.0, (block.center_y - prev.center_y) / pitch)
                if gap <= DUP_ROW_RATIO and any(abs(block.center_y - other.center_y) <= pitch * DUP_ROW_RATIO
                                                and other.x1 < block.x2 and block.x1 < other.x2
                                                for other, _ in score[4]):
                    continue
                error = index - last - gap
                if error > GRID_GAP_TOLERANCE or (measured and error < -GRID_GAP_TOLERANCE):
                    continue
                value = (score[0] + 1, score[1] - abs(error), score[2] + explicit,
                         score[3] + block.score, score[4] + ((block, index),))
                if value[:4] > best[:4]:
                    best = value
            paths[block, index] = best
    return max(paths.values(), key=lambda score: score[:4])[4] if paths else ()


def _has_repeated_label(labels, first, second, center_y, pitch):
    for block, text in labels:
        offset = block.center_y - center_y
        if abs(offset) > pitch * DUP_ROW_RATIO:
            continue
        if all(any(other_text == text and abs(other.center_x - block.center_x) < pitch * 0.3
                   and abs(other.center_y - neighbour.center_y - offset) < pitch * 0.2
                   for other, other_text in labels) for neighbour in (first, second)):
            return True
    return False


def _interior_rows(chosen, blocks, numbers, pitch, allowed, list_box):
    recovered = []
    columns = [block.center_x for block, _ in chosen]
    straight = len(columns) >= 3 and max(columns) - min(columns) <= pitch * 0.6
    labels = [(block, "".join(block.text.casefold().split())) for block in blocks
              if block not in numbers and len(block.text.strip()) >= 3]
    for (first, start), (second, end) in zip(chosen, chosen[1:], strict=False):
        if end - start <= 1:
            continue
        step = (second.center_y - first.center_y) / (end - start)
        if abs(step - pitch) > pitch * 0.2:
            continue
        for index in range(start + 1, end):
            center = first.center_y + (index - start) * step
            candidates = [b for b in numbers if abs(b.center_y - center) < step * 0.3
                          and abs(b.center_x - first.center_x) <= pitch * 0.6
                          and abs(b.center_x - second.center_x) <= pitch * 0.6]
            if candidates:
                block = min(candidates, key=lambda b: (abs(b.center_y - center), -b.score))
                box = _number_row_box(block, pitch, list_box, block.center_y)
            elif straight and _has_repeated_label(labels, first, second, center, pitch):
                box = _number_row_box(first, pitch, list_box, center)
            else:
                continue
            recovered.append(StageRef(allowed[index - 1], box, SOURCE_SEQUENCE))
    return recovered


def _id_index(stage_id, allowed):
    return allowed.index(stage_id) + 1 if stage_id in allowed else None


def _list_content(blocks):
    top = max((b.y2 for b in blocks if b.score >= MIN_SCORE and _LIST_HEADER.search(b.text.strip())), default=None)
    return [b for b in blocks if top is None or b.center_y > top]


def parse(blocks, list_box=None, allowed=ALLOWED_IDS, scale=1.0):
    content = _list_content(_as_blocks(blocks))
    usable = [b for b in content if b.score >= MIN_SCORE and b.text.strip()]
    numbers = {}
    for block in usable:
        options = stage_id_candidates(block.text, allowed)
        if options or _PARTIAL_ID.fullmatch(block.text.strip()):
            numbers[block] = tuple(allowed.index(option) + 1 for option in options)
    pitch, measured = _estimate_pitch(numbers, scale)
    chosen = _select_sequence(numbers, pitch, measured)
    rows = [StageRef(allowed[index - 1], _number_row_box(block, pitch, list_box, block.center_y), SOURCE_NUMBER)
            for block, index in chosen]
    if sequence_gaps(rows, allowed):
        rows.extend(_interior_rows(chosen, usable, numbers, pitch, allowed, list_box))
        rows.sort(key=lambda row: allowed.index(row.stage_id))
    return rows


def _box_center_y(box):
    return (box[1] + box[3]) / 2


def sequence_gaps(rows, allowed=ALLOWED_IDS):
    numbered = [(row, _id_index(row.stage_id, allowed)) for row in rows if row.stage_id]
    gaps = []
    for (first, first_index), (second, second_index) in zip(numbered, numbered[1:], strict=False):
        if first_index is None or second_index is None or second_index - first_index <= 1:
            continue
        first_y = _box_center_y(first.box)
        second_y = _box_center_y(second.box)
        gaps.append(((first_y + second_y) / 2, abs(second_y - first_y)))
    return gaps


def tail_band(rows, list_box, frame_height, allowed=ALLOWED_IDS):
    numbered = [row for row in rows if row.stage_id]
    if not numbered:
        return None
    last_index = _id_index(numbered[-1].stage_id, allowed)
    if last_index is None or last_index >= len(allowed):
        return None
    top = int(numbered[-1].box[3])
    limit = list_box[1] + list_box[3]
    height = int((limit - top) // BAND_HEIGHT_STEP) * BAND_HEIGHT_STEP
    if height < BAND_HEIGHT_STEP:
        return None
    y = top
    if frame_height and frame_height > 0 and y + height > frame_height:
        y = max(0, frame_height - height)
    return Box(list_box[0], y, list_box[2], height)


def find_stage(rows, stage_id, allowed=ALLOWED_IDS):
    if stage_id not in allowed:
        return None
    for row in rows:
        if row.stage_id == stage_id:
            return row
    return None


def target_gap_band(rows, stage_id, list_box):
    """仅用相邻实读编号限定一行 OCR 区域，蛇形地图的横坐标仍须读出。"""
    if stage_id not in ALLOWED_IDS[1:-1]:
        return None
    index = ALLOWED_IDS.index(stage_id)
    upper = find_stage(rows, ALLOWED_IDS[index - 1])
    lower = find_stage(rows, ALLOWED_IDS[index + 1])
    if not upper or not lower or upper.source != SOURCE_NUMBER or lower.source != SOURCE_NUMBER:
        return None
    top, bottom = _box_center_y(upper.box), _box_center_y(lower.box)
    pitch = (bottom - top) / 2
    if pitch < BAND_HEIGHT_STEP:
        return None
    return band_box(list_box, top + pitch, pitch, list_box.y + list_box.height)


def find_gap_number(blocks, stage_id, band):
    numbers = [(block, ids[0]) for block in blocks
               if block.score >= MIN_SCORE and (ids := stage_id_candidates(block.text))]
    if len(numbers) != 1:
        return None
    block, number = numbers[0]
    if block.score < 0.85 or number != stage_id:
        return None
    if not (band.x <= block.center_x < band.x + band.width and band.y <= block.center_y < band.y + band.height):
        return None
    rect = (band.x, band.y, band.width, band.height)
    return StageRef(stage_id, _number_row_box(block, band.height, rect, block.center_y), SOURCE_NUMBER)


def to_block(item, box, upscale):
    x, y = int(box.x), int(box.y)
    return Block(text=item.name, score=item.confidence,
                 x1=x + round(item.x / upscale), y1=y + round(item.y / upscale),
                 x2=x + round((item.x + item.width) / upscale),
                 y2=y + round((item.y + item.height) / upscale))


def _ocr_blocks(ocr_region, box, scale):
    rects = ocr_tiles(box.x, box.y, box.width, box.height,
                      ocr_tile_overlap(scale), scale)
    regions = [box]
    if len(rects) > 1:
        regions.extend(Box(x, y, width, height, name=box.name) for x, y, width, height in rects)
    blocks = []
    for region in regions:
        blocks.extend(ocr_region(region))
    return blocks


def _dedup_blocks(blocks, scale):
    tolerance = max(1.0, row_pitch_fallback(scale) * DUP_ROW_RATIO)
    kept = []
    for block in sorted(blocks, key=lambda item: item.score, reverse=True):
        kind = tuple(stage_id_candidates(block.text)) or "".join(block.text.casefold().split())
        if all(kind != other_kind or abs(block.center_y - other.center_y) > tolerance
               or block.x1 >= other.x2 or other.x1 >= block.x2
               for other, other_kind in kept):
            kept.append((block, kind))
    return [block for block, _ in kept]


def _stage_blocks(ocr_region, list_box, frame_height, scale, notes):
    blocks = _ocr_blocks(ocr_region, list_box, scale)
    blocks = _dedup_blocks(blocks, scale)
    usable = [b for b in _list_content(blocks) if b.score >= MIN_SCORE]
    numbers = [b for b in usable if stage_id_candidates(b.text)]
    anchors = [b for b in usable if is_stage_anchor(b.text) and b not in numbers]
    notes.append(f"列表区 OCR {len(blocks)} 块（编号 {len(numbers)} 个、锚点 {len(anchors)} 个）")
    tolerance = row_pitch_fallback(scale) * DUP_ROW_RATIO
    missing = [a for a in anchors if not any(abs(a.center_y - b.center_y) <= tolerance for b in numbers)]
    if numbers and not missing:
        return blocks
    if missing:
        bands = anchor_bands(missing, list_box, frame_height, scale) if not numbers else [
            band_box(list_box, a.center_y, row_pitch_fallback(scale), frame_height) for a in missing]
        notes.append(f"按行锚点切片补扫 {len(bands)} 条")
    else:
        bands = uniform_bands(list_box, frame_height, scale)
        notes.append(f"无编号且无行锚点，按标定行距均匀切片补扫 {len(bands)} 条")
    for band in bands:
        blocks.extend(_ocr_blocks(ocr_region, band, scale))
    merged = _dedup_blocks(blocks, scale)
    logger.debug(f"切片补扫去重：{len(blocks)} -> {len(merged)} 块：{[block.text for block in merged]}")
    return merged


def _parse_rows(ocr_region, box, blocks, frame_height, scale, notes):
    list_rect = (box.x, box.y, box.width, box.height)
    rows = parse(blocks, list_box=list_rect, scale=scale)
    if 0 < len(rows) <= 2 and rows[0].stage_id != ALLOWED_IDS[0] and rows[0].box[1] > box.y + row_pitch_fallback(scale):
        height = min(ocr_scale.TILE_LIMIT, band_height(rows[-1].box[3] - box.y))
        if height < box.height:
            head = ocr_region(Box(box.x, box.y, box.width, height))
            blocks.extend(b for b in head if b.center_y < rows[0].box[3])
            notes.append("稀疏列表顶部整列补扫")
            rows = parse(_dedup_blocks(blocks, scale), list_box=list_rect, scale=scale)
    bands = [band_box(box, center_y, height, frame_height)
             for center_y, height in sequence_gaps(rows)]
    tail = tail_band(rows, list_rect, frame_height)
    if tail is not None:
        bands.append(tail)
    if not bands:
        return rows
    before = len(blocks)
    notes.append(f"缺失行补扫 {len(bands)} 处")
    for band in bands:
        blocks.extend(_ocr_blocks(ocr_region, band, scale))
    if len(blocks) == before:
        logger.debug("缺失行补扫没有新块，跳过重解析")
        return rows
    repaired = parse(_dedup_blocks(blocks, scale), list_box=list_rect,
                     scale=scale)
    logger.debug(f"缺口补扫：{len(rows)} -> {len(repaired)} 行")
    return repaired


def read_rows(ocr_region, list_box, frame_height, scale):
    """ocr_region 返回的 Block 须使用同一帧的整图坐标，见 EventStageMixin._ocr_region。"""
    notes = []
    blocks = _stage_blocks(ocr_region, list_box, frame_height, scale, notes)
    rows = _parse_rows(ocr_region, list_box, blocks, frame_height, scale, notes)
    return rows, notes
