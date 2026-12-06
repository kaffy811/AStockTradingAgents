"""Conserve rotated native glyphs and bind capital-tool columns, never new facts."""
from __future__ import annotations

import math
import re
import hashlib
import json
from collections.abc import Iterator
from statistics import median
from typing import Any

from pdfminer.layout import LTChar, LTContainer

ROTATION_VERSION = 'native-capital-tool-geometry-v1'


def glyphs(node: Any) -> Iterator[LTChar]:
    if isinstance(node, LTChar):
        if node.get_text().strip():
            yield node
    elif isinstance(node, LTContainer):
        for child in node:
            yield from glyphs(child)


def orientation(char: LTChar) -> int | None:
    a, b, _, _, _, _ = char.matrix
    angle = math.degrees(math.atan2(b, a)) % 360
    return next((value for value in (0, 90, 180, 270)
                 if min(abs(angle-value), 360-abs(angle-value)) < .1), None)


def transform(box: tuple[float, ...], width: float) -> list[float]:
    """PDF bottom-left -> clockwise-normalized bottom-left; invertible."""
    x0, y0, x1, y1 = box
    return [y0, width-x1, y1, width-x0]


def normalized(box: list[float], width: float, height: float) -> list[float]:
    x0, y0, x1, y1 = box
    return [round(x0/width, 6), round(1-y1/height, 6), round(x1/width, 6), round(1-y0/height, 6)]


def union(items: list[dict[str, Any]], key: str = 'bbox') -> list[float]:
    return [min(x[key][0] for x in items), min(x[key][1] for x in items),
            max(x[key][2] for x in items), max(x[key][3] for x in items)]


def reading_rows(items: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    grouped: list[tuple[float, list[dict[str, Any]]]] = []
    for char in sorted(items, key=lambda c: (-(c['bbox'][1]+c['bbox'][3])/2, c['bbox'][0])):
        center = (char['bbox'][1]+char['bbox'][3])/2
        if not grouped or abs(grouped[-1][0]-center) > 3:
            grouped.append((center, []))
        grouped[-1][1].append(char)
    rows = []
    for _, chars in grouped:
        cells: list[list[dict[str, Any]]] = []
        for char in sorted(chars, key=lambda c: c['bbox'][0]):
            if not cells or char['bbox'][0]-cells[-1][-1]['bbox'][2] > max(3, (char['bbox'][3]-char['bbox'][1])*.8):
                cells.append([])
            cells[-1].append(char)
        rows.append([{'text': ''.join(c['text'] for c in cell), 'bbox': union(cell),
                      'original_bbox': union(cell, 'original_bbox'), 'glyph_indices': [c['index'] for c in cell]}
                     for cell in cells])
    return rows


def capital_table(rows: list[list[dict[str, Any]]], width: float) -> dict[str, Any] | None:
    """Column IDs, not amounts/positions alone, identify a capital instrument."""
    header = next((row for row in rows if any(c['text'] == '标识码' for c in row)), None)
    title = ''.join(c['text'] for row in rows[:4] for c in row)
    if not header or '资本工具主要特征' not in title:
        return None
    label = next(i for i, c in enumerate(header) if c['text'] == '标识码')
    tools = header[label+1:]
    if len(tools) < 2 or len({c['text'] for c in tools}) != len(tools) or any(
            re.fullmatch(r'[A-Za-z0-9.-]{3,24}', c['text']) is None for c in tools):
        return None
    issuer = next((r for r in rows if any(c['text']=='发行机构' for c in r)), None)
    if issuer is None or len(issuer[-len(tools):]) != len(tools):
        return None
    # These source columns are left-aligned. Midpoints of short header strings
    # would cut long redemption terms into the next instrument. Derive stable
    # left anchors from BOTH header rows, retaining a small inter-column margin.
    anchors = [min(c['bbox'][0], issuer[-len(tools)+i]['bbox'][0]) for i,c in enumerate(tools)]
    pitch = median(b-a for a,b in zip(anchors,anchors[1:]))
    if pitch <= 0 or any(abs((b-a)-pitch) > pitch*.15 for a,b in zip(anchors,anchors[1:])):
        return None
    boundaries = [x-pitch*.08 for x in anchors] + [min(width, anchors[-1]+pitch*.92)]
    columns = [{'instrument_id': c['text'], 'issuer': issuer[-len(tools)+i]['text'],
                'canonical_header_bbox': c['bbox'], 'original_header_bbox': c['original_bbox']}
               for i, c in enumerate(tools)]
    fields: list[dict[str, Any]] = []
    current = None
    for row in rows:
        if row is header or row is issuer or not row:
            continue
        first = row[0]['text']
        field = re.fullmatch(r'(?:[1-9]|1[0-9]|2[0-9])(?:[a-z])?', first)
        if field:
            current = {'field_code': first, 'label_fragments': [], 'cells': {c['text']: [] for c in tools}}
            fields.append(current)
            row = row[1:]
        if current is None:
            continue
        for cell in row:
            center = (cell['bbox'][0]+cell['bbox'][2])/2
            if center < boundaries[0]:
                current['label_fragments'].append(cell)
                continue
            col = next((i for i in range(len(tools)) if boundaries[i] <= center < boundaries[i+1]), None)
            if col is None or cell['bbox'][0] < boundaries[col]-3 or cell['bbox'][2] > boundaries[col+1]+3:
                return None  # A cell crossing column identity is not safe to join.
            current['cells'][tools[col]['text']].append(cell)
    if not fields or any(not f['label_fragments'] or any(not cells for cells in f['cells'].values()) for f in fields):
        return None
    for field in fields:
        field['label'] = ''.join(c['text'] for c in field['label_fragments'])
        field['values'] = {key: ''.join(c['text'] for c in cells) for key,cells in field['cells'].items()}
    # Semantic constraints are source interpretation boundaries, not accepted metrics.
    regulatory = next((f for f in fields if f['field_code']=='7'), None)
    amount_context = {'regulatory_capital': {
        'raw_label': regulatory['label'], 'unit': 'million_CNY'
        if '单位：百万元人民币' in regulatory['label'] else 'unconfirmed'} if regulatory else None,
        'face_value': {'unit': 'not_independently_confirmed_by_this_row',
                       'policy': 'retain raw currency text; do not inherit regulatory-capital scale'}}
    return {'role': 'capital_instrument_terms', 'columns': columns, 'fields': fields,
            'amount_context': amount_context,
            'group_financial_fact_admission': False,
            'amount_policy': 'regulatory_capital_amount_and_face_value_are_distinct_per_instrument',
            'redemption_policy': 'issuer_option_is_not_fixed_maturity_or_executed_redemption'}


def recover(layout: Any, page_number: int) -> dict[str, Any] | None:
    all_chars = list(glyphs(layout))
    rotated = [c for c in all_chars if orientation(c) == 90]
    if not all_chars or len(rotated) < 100 or len(rotated)/len(all_chars) < .8:
        return None
    if any(orientation(c) not in {0, 90} for c in all_chars):
        return None
    items = [{'index': i, 'text': c.get_text(), 'matrix': list(c.matrix),
              'original_bbox': list(c.bbox), 'bbox': transform(c.bbox, layout.width)}
             for i,c in enumerate(rotated)]
    rows = reading_rows(items)
    table = capital_table(rows, layout.height)
    if table is None:
        return None
    used = [i for row in rows for c in row for i in c['glyph_indices']]
    if sorted(used) != list(range(len(items))):
        return None
    # Unrotated headers are retained in their physical orientation, separately.
    horizontal = [c for c in all_chars if orientation(c) == 0]
    horizontal_items = [{'index':len(items)+i, 'text':c.get_text(), 'matrix':list(c.matrix),
                         'bbox':list(c.bbox), 'original_bbox':list(c.bbox)} for i,c in enumerate(horizontal)]
    header_rows = reading_rows(horizontal_items)
    prefix = '\n'.join('  '.join(c['text'] for c in row) for row in header_rows)
    lines = ['  '.join(c['text'] for c in row) for row in rows]
    blocks = []
    for index, row in enumerate(rows, 1):
        box = union(row, 'original_bbox')
        blocks.append({'block_id': f'p{page_number}-rotated-b{index}', 'text': lines[index-1],
                       'bbox': normalized(box, layout.width, layout.height),
                       'canonical_cells': row, 'source_method': ROTATION_VERSION})
    if prefix:
        blocks.insert(0, {'block_id': f'p{page_number}-horizontal-header', 'text': prefix,
                         'bbox': normalized(list(union([{'bbox':list(c.bbox)} for c in horizontal])), layout.width,layout.height),
                         'source_method': 'native_horizontal_header'})
    return {'text': '\n'.join([prefix, *lines]), 'blocks': blocks, 'table_rows': [],
            'native_geometry': {'version': ROTATION_VERSION, 'angle': 90, 'physical_rotate_metadata': 0,
                 'forward_matrix': [0, -1, 1, 0, 0, layout.width],
                 'inverse_matrix': [0, 1, -1, 0, layout.width, 0],
                 'source_dimensions': [layout.width,layout.height],
                 'canonical_dimensions': [layout.height,layout.width],
                 'glyphs': items, 'horizontal_glyphs': horizontal_items,
                 'rotated_glyph_count': len(items), 'all_glyph_count': len(all_chars),
                 'horizontal_glyph_count': len(horizontal), 'conserved': True},
            'capital_instrument_table': table}


def validate_continuations(pages: list[dict[str, Any]]) -> None:
    previous = None
    for current in pages:
        right = current.get('capital_instrument_table')
        if not right:
            previous = None
            continue
        new = [int(re.match(r'\d+',f['field_code'])[0]) for f in right['fields']]
        if min(new) <= 3:
            group = {'page':current['physical_page'],'columns':right['columns']}
            right['economic_source_group'] = hashlib.sha256(json.dumps(group,sort_keys=True).encode()).hexdigest()
            previous = current
            continue
        if previous is None:
            raise ValueError('CAPITAL_TABLE_CONTINUATION_PARENT_MISSING')
        left = previous['capital_instrument_table']
        if ([c['instrument_id'] for c in left['columns']] != [c['instrument_id'] for c in right['columns']]
                or [c['issuer'] for c in left['columns']] != [c['issuer'] for c in right['columns']]):
            raise ValueError('CAPITAL_TABLE_CONTINUATION_IDENTITY_MISMATCH')
        old = [int(re.match(r'\d+',f['field_code'])[0]) for f in left['fields']]
        if max(old)+1 != min(new):
            raise ValueError('CAPITAL_TABLE_CONTINUATION_ORDER_MISMATCH')
        right['continuation_of_physical_page'] = previous['physical_page']
        right['economic_source_group'] = left['economic_source_group']
        previous = current


def geometry_ready(page: dict[str, Any]) -> bool:
    """Recompute transforms, glyph conservation and table assignment on replay."""
    geometry = page.get('native_geometry', {})
    items = geometry.get('glyphs', [])
    horizontal = geometry.get('horizontal_glyphs', [])
    dimensions = geometry.get('source_dimensions', [])
    if (geometry.get('version') != ROTATION_VERSION or geometry.get('angle') != 90
            or len(dimensions) != 2 or not items or geometry.get('conserved') is not True
            or geometry.get('rotated_glyph_count') != len(items)
            or geometry.get('horizontal_glyph_count') != len(horizontal)
            or geometry.get('all_glyph_count') != len(items)+len(horizontal)):
        return False
    try:
        import math
        if any(type(d) not in {int, float} or not math.isfinite(d) or d <= 0 for d in dimensions):
            return False
        if any(len(c['bbox']) != 4 or len(c['original_bbox']) != 4
               or len(c['matrix']) != 6
               or any(type(n) not in {int, float} or not math.isfinite(n)
                      for n in [*c['bbox'], *c['original_bbox'], *c['matrix']])
               or c['bbox'][0] > c['bbox'][2] or c['bbox'][1] > c['bbox'][3]
               or c['original_bbox'][0] > c['original_bbox'][2] or c['original_bbox'][1] > c['original_bbox'][3]
               for c in items + horizontal):
            return False
        if any(len(c['bbox'])!=4 or len(c['original_bbox'])!=4
               or any(abs(a-b)>1e-6 for a,b in zip(c['bbox'], transform(c['original_bbox'], dimensions[0]))) for c in items):
            return False
        if [c['index'] for c in items] != list(range(len(items))):
            return False
        rows = reading_rows(items)
        actual = [b['text'] for b in page['blocks'] if b.get('source_method')==ROTATION_VERSION]
        if actual != ['  '.join(c['text'] for c in row) for row in rows]:
            return False
        expected = capital_table(rows, dimensions[1])
        observed = page.get('capital_instrument_table', {})
        if expected is None or any(observed.get(k)!=v for k,v in expected.items()):
            return False
        return all(c.get('text') and len(c['matrix'])==6 for c in items+horizontal)
    except (KeyError, TypeError, ValueError, IndexError):
        return False
