# pyright: reportOptionalMemberAccess=false

import json
import os
import unittest
from unittest.mock import patch

from ok.feature.Box import Box

from src import event_stage as es
from src import ocr_scale

FIXTURES = os.path.join('tests', 'fixtures', 'event_stage')


def _parse(name, level):
    with open(os.path.join(FIXTURES, f'{name}.json'), encoding='utf-8') as fh:
        data = json.load(fh)
    scale = min(data['size'][0] / 2560, data['size'][1] / 1440)
    return es.parse(data[level], list_box=data['list_box'], scale=scale), data


def _block(text, x=1000, y=400, width=200, height=40, score=0.95):
    return es.Block(text=text, score=score, x1=x, y1=y, x2=x + width, y2=y + height)


class TestEventStageFixtures(unittest.TestCase):
    LIST_EXPECTED = {
        '01': [f'1-{index:02d}' for index in range(8, 13)],
        '02': [f'1-{index:02d}' for index in range(5, 13)],
        '03': [f'1-{index:02d}' for index in range(6, 13)],
        '04': ['1-01'],
        '05': ['1-01', '1-02'],
        '06': ['1-01', '1-02', '1-03'],
        '07': ['1-01'],
        '08': [f'1-{index:02d}' for index in range(5, 10)],
        '09': [f'1-{index:02d}' for index in range(3, 7)],
        '10': [f'1-{index:02d}' for index in range(5, 13)],
        '21': ['1-09', '1-10', '1-11'],
    }

    def test_list_layer_yields_selectable_rows(self):
        for name, expected in self.LIST_EXPECTED.items():
            with self.subTest(fixture=name):
                rows, data = _parse(name, 'list')
                self.assertEqual(expected, [row.stage_id for row in rows])
                list_box = data['list_box']
                for row in rows:
                    self.assertGreaterEqual(row.box[0], list_box[0])
                    self.assertLessEqual(row.box[2], list_box[0] + list_box[2])

    def test_rows_stay_within_allowed_candidate_set(self):
        for name in self.LIST_EXPECTED:
            with self.subTest(fixture=name):
                rows, _ = _parse(name, 'full')
                for row in rows:
                    self.assertIn(row.stage_id, es.ALLOWED_IDS + (None,))

    def test_full_layer_reads_chat_share_text(self):
        rows, _ = _parse('04', 'full')
        self.assertEqual(['1-01'], [row.stage_id for row in rows])

    def test_locked_page_needs_list_pipeline_for_arrow_prefixed_number(self):
        rows, _ = _parse('07', 'full')
        self.assertEqual([], [row.stage_id for row in rows])
        rows, _ = _parse('07', 'list')
        self.assertEqual(['1-01'], [row.stage_id for row in rows])

    def test_low_contrast_rows_only_readable_from_list_pipeline(self):
        rows, _ = _parse('02', 'full')
        self.assertEqual([], [row.stage_id for row in rows])
        rows, _ = _parse('02', 'list')
        self.assertEqual(self.LIST_EXPECTED['02'], [row.stage_id for row in rows])

    def test_truncated_number_is_recovered_by_sequence_geometry(self):
        for level in ('full', 'list'):
            with self.subTest(level=level):
                rows, _ = _parse('08', level)
                self.assertEqual(self.LIST_EXPECTED['08'], [row.stage_id for row in rows])

    def test_snake_layout_rows_stay_in_their_columns(self):
        rows, data = _parse('09', 'list')
        self.assertEqual(self.LIST_EXPECTED['09'], [row.stage_id for row in rows])
        for row in rows:
            self.assertLess(row.box[2] - row.box[0], data['list_box'][2] / 2)

    def test_missing_round_uses_number_column_for_sweep(self):
        rows, _ = _parse('10', 'list')
        target = es.find_stage(rows, '1-07')
        self.assertEqual(es.SOURCE_SEQUENCE, target.source)
        left, top, right, bottom = target.box
        self.assertAlmostEqual(1032, (left + right) / 2, delta=8)
        self.assertAlmostEqual(684, (top + bottom) / 2, delta=8)

    def test_decorated_numbers_survive_misread_prefix(self):
        rows, _ = _parse('21', 'full')
        self.assertEqual(self.LIST_EXPECTED['21'], [row.stage_id for row in rows])

    def test_find_stage_locates_sweep_target(self):
        rows, _ = _parse('01', 'list')
        self.assertEqual('1-10', es.find_stage(rows, '1-10').stage_id)
        self.assertIsNone(es.find_stage(rows, '2-01'))
        self.assertIsNone(es.find_stage(rows, '1-01'))


class TestEventStageBlocks(unittest.TestCase):
    def test_target_band_uses_both_numbered_neighbours_but_not_their_column(self):
        box = Box(810, 0, 622, 1228)
        rows = [es.StageRef("1-10", (1180, 375, 1299, 477), es.SOURCE_NUMBER),
                es.StageRef("1-12", (1182, 731, 1297, 833), es.SOURCE_NUMBER)]
        band = es.target_gap_band(rows, "1-11", box)
        self.assertEqual((810, 508, 622, 192), (band.x, band.y, band.width, band.height))
        number = es.Block("11", 0.98, 999, 588, 1019, 618)
        row = es.find_gap_number([number], "1-11", band)
        self.assertEqual(("1-11", es.SOURCE_NUMBER), (row.stage_id, row.source))
        x1, y1, x2, y2 = row.box
        self.assertEqual((1009, 603), ((x1 + x2) / 2, (y1 + y2) / 2))

    def test_no_target_band_for_missing_inferred_or_overlapping_neighbours(self):
        box = Box(810, 0, 622, 1228)
        first = es.StageRef("1-08", (940, 300, 1060, 400), es.SOURCE_NUMBER)
        for other in (es.StageRef("1-10", (940, 520, 1060, 620), es.SOURCE_SEQUENCE),
                      es.StageRef("1-11", (940, 520, 1060, 620), es.SOURCE_NUMBER),
                      es.StageRef("1-10", first.box, es.SOURCE_NUMBER)):
            self.assertIsNone(es.target_gap_band([first, other], "1-09", box))
        for target in ("1-01", "1-16", "2-11"):
            self.assertIsNone(es.target_gap_band([first], target, box))

    def test_narrow_gap_requires_a_unique_readable_target(self):
        band = Box(810, 508, 622, 192)
        target = es.Block("1-11", 1, 999, 588, 1019, 618)
        other = es.Block("12", 1, 1220, 578, 1250, 613)
        noisy = es.Block("11", 0.61, 999, 588, 1019, 618)
        outside = es.Block("11", 1, 999, 730, 1019, 760)
        for blocks in ([], [other], [target, other], [noisy], [outside], [es.Block("0/5", 1, 999, 588, 1019, 618)]):
            with self.subTest(blocks=blocks):
                self.assertIsNone(es.find_gap_number(blocks, "1-11", band))
        self.assertIsNone(es.find_gap_number([es.Block("16", 1, 999, 588, 1019, 618)], "1-06", band))

    def test_stage_id_variants(self):
        cases = {
            'EVENT V1-06': ['1-06'],
            'Eoent1-11': ['1-11'],
            'Bvent １ — ０７': ['1-07'],
            '1-S EVENT': ['1-05'],
            'ROUND 7': ['1-07'],
            'EVENT V1O6': ['1-06'],
            'EVENT V1-O8': ['1-08'],
            'EVENT V 1=1O': ['1-10'],
            'EVENT 1-1': ['1-01'],
            'EVENT T2': ['1-02'],
            'X-1-6 EVENT': ['1-06'],
            '1-11': ['1-11'],
            'H1-06': ['1-06'],
            '01-06': ['1-06'],
            'EVENT V1-16': ['1-16'],
            'EVENT V1-OB': ['1-08'],
            '&VENT 1-1': ['1-01'],
            '&VENT1-1': ['1-01'],
            'Y1-03': ['1-03'],
            'Y 1-10': ['1-10'],
            '》1-01': ['1-01'],
            '-07': ['1-07'],
            '04': ['1-04'],
            '16': ['1-16', '1-06'],
            '11': ['1-11', '1-01'],
            'EVENT Y': [],
            '116': ['1-16'],
            '1-17': [],
        }
        for text, expected in cases.items():
            self.assertEqual(expected, es.stage_id_candidates(text), text)

    def test_first_stage_does_not_click_header_counter(self):
        blocks = [_block('2', y=80), _block('加成奖励妮姬', y=180),
                  _block('1', x=1500, y=182, score=0.99), _block('event', y=380),
                  _block('1-1', y=412, score=0.81)]
        rows = es.parse(blocks)
        self.assertEqual(['1-01'], [row.stage_id for row in rows])
        self.assertEqual(432, (rows[0].box[1] + rows[0].box[3]) / 2)

    def test_partial_and_decorative_blocks_cannot_create_a_stage(self):
        for text in ('PI', 'I.M.R', '1.M.R.', 'の-1-', '-1-', '1-', '1- EVENT', '1-SCORE'):
            self.assertEqual([], es.stage_id_candidates(text), text)

    def test_missed_numbers_require_aligned_repeated_labels(self):
        numbers = [_block('5', y=400), _block('6', y=520), _block('9', y=880), _block('10', y=1000)]
        labels = [_block('Team Name', x=1300, y=y) for y in (520, 640, 760, 880)]
        rows = es.parse(numbers + labels)
        self.assertEqual([f'1-{i:02d}' for i in range(5, 11)], [r.stage_id for r in rows])
        self.assertEqual([es.SOURCE_SEQUENCE] * 2, [r.source for r in rows[2:4]])
        for evidence in ([], labels[1:-1], [_block('Team Name', x=1550, y=640), labels[0], labels[-1]]):
            rows = es.parse(numbers + evidence)
            self.assertEqual(['1-05', '1-06', '1-09', '1-10'], [r.stage_id for r in rows])

    def test_no_interpolation_across_map_columns_or_outside_sequence(self):
        numbers = [_block('5', y=400), _block('6', y=520, x=1350), _block('8', y=760)]
        labels = [_block('Team', x=1200, y=y) for y in (280, 400, 520, 640, 760, 880)]
        rows = es.parse(numbers + labels)
        self.assertEqual(['1-05', '1-06', '1-08'], [r.stage_id for r in rows])

    def test_same_band_columns_are_ordered_by_id_even_if_ocr_is_reversed(self):
        rows = es.parse([_block('1-06', x=1000, y=397), _block('1-05', x=1400), _block('1-07', x=1400)])
        self.assertEqual(['1-05', '1-06'], [r.stage_id for r in rows])
        self.assertGreater(rows[0].box[0], rows[1].box[0])

    def test_small_event_list_keeps_first_stage_when_anchor_misread(self):
        blocks = [
            _block('tage List', y=250, height=20),
            _block('Q、加成奖励妮姬', y=280, height=30),
            _block('&vent 1-1', y=330, height=30),
            _block('+ + Access Denied ++', y=505, height=20),
            _block('++Access Denied + +', y=623, height=20),
            _block('+ +  Alccess Denied ++', y=741, height=20),
        ]
        rows = es.parse(blocks, list_box=(681, 245, 522, 621))
        self.assertEqual(['1-01'], [row.stage_id for row in rows])

    def test_sequence_gaps_detects_missing_row(self):
        rows = es.parse([_block('1-06', y=400), _block('1-07', y=520), _block('1-09', y=760)])
        gaps = es.sequence_gaps(rows)
        self.assertEqual(1, len(gaps))
        self.assertAlmostEqual(660, gaps[0][0], delta=1)
        self.assertAlmostEqual(240, gaps[0][1], delta=1)

    def test_sequence_gaps_handles_multiple_missing_rows(self):
        rows = es.parse([_block('1-06', y=400), _block('1-09', y=880)])
        gaps = es.sequence_gaps(rows)
        self.assertEqual(1, len(gaps))
        self.assertAlmostEqual(660, gaps[0][0], delta=1)
        self.assertAlmostEqual(480, gaps[0][1], delta=1)

    def test_sequence_gaps_empty_when_continuous(self):
        rows = es.parse([_block('1-06', y=400), _block('1-07', y=520), _block('1-08', y=640)])
        self.assertEqual([], es.sequence_gaps(rows))

    def test_candidate_set_covers_sixteen_stages(self):
        self.assertEqual(16, len(es.ALLOWED_IDS))
        self.assertEqual('1-16', es.ALLOWED_IDS[-1])
        self.assertEqual(['1-16'], es.stage_id_candidates('H1-16'))

    def test_snake_number_rows_narrow_to_own_column(self):
        rows = es.parse([_block('1-03', x=1000, y=400), _block('1-04', x=1400, y=400)])
        left, right = rows[0], rows[1]
        self.assertEqual('1-03', left.stage_id)
        self.assertEqual('1-04', right.stage_id)
        self.assertLess(left.box[2], right.box[0])
        self.assertGreater(left.box[0], 1000 - 50)

    def test_conflicting_readings_of_one_row_keep_the_sequence_id(self):
        for fragment_y in (545, 575):
            blocks = [_block('EVENT 1-3', x=1010, y=238, width=161, height=40),
                      _block('EVENT1-4', x=848, y=338, width=160, height=40),
                      _block('EVENT1-5', x=1016, y=438, width=152, height=40),
                      _block('16', x=1010, y=fragment_y, width=60, height=40),
                      _block('EVENT 1-6', x=846, y=545, width=172, height=40)]
            rows = es.parse(blocks, list_box=(741, 0, 569, 1122), scale=0.779)
            self.assertEqual(['1-03', '1-04', '1-05', '1-06'], [row.stage_id for row in rows],
                             f'碎片 y={fragment_y}')

    def test_ambiguous_two_digit_reading_resolves_by_position(self):
        rows = es.parse([_block('EVENT 1-3', x=1010, y=238, width=161, height=40),
                         _block('EVENT1-4', x=848, y=338, width=160, height=40),
                         _block('EVENT1-5', x=1016, y=438, width=152, height=40),
                         _block('16', x=846, y=545, width=172, height=40)],
                        list_box=(741, 0, 569, 1122), scale=0.779)
        self.assertEqual(['1-03', '1-04', '1-05', '1-06'], [row.stage_id for row in rows])

    def test_stacked_readings_leave_one_row_per_list_position(self):
        rows = es.parse([_block('1-04', y=400), _block('1-05', x=1000, y=520), _block('1-06', x=1400, y=520)])
        self.assertEqual(['1-04', '1-05', '1-06'], [row.stage_id for row in rows])
        rows = es.parse([_block('1-04', y=400), _block('1-05', y=520), _block('1-06', x=1010, y=522)])
        self.assertEqual(['1-04', '1-05'], [row.stage_id for row in rows])

    def test_duplicate_number_blocks_merge_into_one_row(self):
        rows = es.parse([_block('1-04', y=280), _block('1-05', y=400), _block('》1-05', x=1010, y=402)])
        self.assertEqual(['1-04', '1-05'], [row.stage_id for row in rows])

    def test_snake_layout_columns_are_not_merged(self):
        rows = es.parse([_block('1-04', x=1000, y=400), _block('1-05', x=1400, y=400)])
        self.assertEqual(['1-04', '1-05'], [row.stage_id for row in rows])

    def test_anchor_block_alone_is_not_a_row(self):
        rows = es.parse([_block('EVENT', y=400), _block('1-08', y=436)])
        self.assertEqual(['1-08'], [row.stage_id for row in rows])

    def test_noise_texts_are_not_stage_ids(self):
        for text in ('PART1', '活动剧情第1部', '0/5', '107.01.8', '-/-', 'REPEAT >>', 'STAGE LIST', '加成奖励妮姬',
                     'ADD 2', '5/5', '015', '515', '0:', '2045F', '-Rt 003krz-2.0s', '2937628F. RtD2Dkr2-22s',
                     'Updated Path data', 'Active System Log', 'CAUTION : Sign', 'PROTOCOL.ux', 'EVENI'):
            self.assertEqual([], es.stage_id_candidates(text), text)
        self.assertEqual(0, es.count_numbers([_block(text) for text in ('PART1', '0/5', 'ADD 2')]))

    def test_noise_blocks_are_not_rows(self):
        blocks = [
            _block('-7-', x=1553, y=269, width=65, height=33, score=0.63),
            _block('PI', x=1660, y=227, width=18, height=21, score=0.83),
            _block('EVENT 1-1', x=1332, y=344, width=123, height=39, score=0.98),
            _block('REPEAT》', x=1250, y=386, width=90, height=24, score=0.91),
            _block('EVENT 1-2', x=1124, y=469, width=129, height=43, score=0.93),
            _block('7', x=1292, y=613, width=26, height=18, score=0.64),
            _block('Access', x=1140, y=610, width=116, height=30, score=0.96),
            _block('Denied', x=1300, y=608, width=120, height=32, score=1.0),
        ]
        rows = es.parse(blocks, list_box=(950, 0, 729, 1440))
        self.assertEqual(['1-01', '1-02'], [row.stage_id for row in rows])

    def test_sequence_snaps_misread_to_expected_next(self):
        blocks = [_block('1-6', y=400), _block('1.2', y=520), _block('1-8', y=640)]
        rows = es.parse(blocks)
        self.assertEqual(['1-06', '1-07', '1-08'], [row.stage_id for row in rows])
        self.assertEqual(es.SOURCE_SEQUENCE, rows[1].source)

    def test_leading_noise_cannot_shift_the_sequence(self):
        blocks = [_block('-1-', x=1553, y=269, width=65, height=33, score=0.81),
                  _block('1-05', y=420), _block('1-06', y=540), _block('1-07', y=660)]
        rows = es.parse(blocks)
        self.assertEqual(['1-05', '1-06', '1-07'], [row.stage_id for row in rows])

    def test_row_pitch_follows_resolution_scale(self):
        self.assertEqual(es.ROW_PITCH_AT_REF, es.row_pitch_fallback(1.0))
        self.assertAlmostEqual(es.ROW_PITCH_AT_REF * 0.75, es.row_pitch_fallback(0.75))
        self.assertEqual(es.ROW_PITCH_AT_REF, es.row_pitch_fallback(0.0))

    def test_row_pitch_measures_number_line_gaps(self):
        blocks = [_block('1-04', y=400), _block('1-05', y=580), _block('1-06', y=760)]
        self.assertAlmostEqual(180, es.row_pitch(blocks), delta=1)
        self.assertAlmostEqual(es.ROW_PITCH_AT_REF, es.row_pitch([_block('1-04', y=400)]))
        self.assertAlmostEqual(es.ROW_PITCH_AT_REF * 0.5, es.row_pitch([_block('1-04', y=400)], scale=0.5))

    def test_single_short_gap_does_not_override_regular_pitch(self):
        blocks = [_block(str(i), y=y) for i, y in enumerate((340, 400, 520, 640, 760), start=1)]
        self.assertEqual(120, es.row_pitch(blocks))


class TestEventStageLayout(unittest.TestCase):
    LIST_BOX = Box(950, 342, 729, 867, confidence=1, name='list')

    def test_list_strip_expands_to_full_height(self):
        box = es.list_strip(self.LIST_BOX, 1440)
        self.assertEqual((950, 0, 729, 1440), (box.x, box.y, box.width, box.height))
        self.assertEqual(self.LIST_BOX.name, box.name)

    def test_list_strip_keeps_annotation_without_height(self):
        self.assertEqual(self.LIST_BOX, es.list_strip(self.LIST_BOX, 0))

    def test_band_height_quantizes_to_fixed_steps(self):
        self.assertEqual(32, es.BAND_HEIGHT_STEP)
        self.assertEqual(32, es.band_height(1))
        self.assertEqual(64, es.band_height(33))
        self.assertEqual(64, es.band_height(64))
        self.assertEqual(96, es.band_height(88))
        self.assertEqual(es.band_height(89), es.band_height(88))
        self.assertEqual(0, es.band_height(200) % es.BAND_HEIGHT_STEP)

    def test_band_box_clamps_into_frame(self):
        list_box = Box(950, 0, 729, 1124, confidence=1, name='list')
        top = es.band_box(list_box, 10, 88, 1000)
        bottom = es.band_box(list_box, 990, 88, 1000)
        self.assertEqual(0, top.y)
        self.assertEqual(96, top.height)
        self.assertEqual(96, bottom.height)
        self.assertEqual(1000 - 96, bottom.y)
        self.assertEqual((list_box.x, list_box.width), (top.x, top.width))

    def test_anchor_bands_extrapolate_missing_row(self):
        anchors = [es.Block(text='eni', score=0.9, x1=1200, y1=400, x2=1230, y2=420),
                   es.Block(text='eni', score=0.9, x1=1200, y1=520, x2=1230, y2=540),
                   es.Block(text='vent', score=0.9, x1=1200, y1=760, x2=1240, y2=780)]
        bands = es.anchor_bands(anchors, self.LIST_BOX, 1440, 1.0)
        centers = [band.y + band.height / 2 for band in bands]
        self.assertEqual(4, len(bands))
        self.assertIn(650, centers)

    def test_uniform_bands_covers_full_strip_within_cap(self):
        bands = es.uniform_bands(es.list_strip(self.LIST_BOX, 1440), 1440, 1.0)
        self.assertEqual(12, len(bands))
        self.assertEqual(es.band_height(es.ROW_PITCH_AT_REF), bands[0].height)

    def test_anchor_pitch_falls_back_without_gaps(self):
        self.assertAlmostEqual(es.ROW_PITCH_AT_REF, es.anchor_pitch([], 1.0))
        single = es.Block(text='EVENT', score=0.9, x1=1200, y1=400, x2=1300, y2=430)
        self.assertAlmostEqual(es.ROW_PITCH_AT_REF * 0.5, es.anchor_pitch([single], 0.5))

    def test_anchor_fragments_are_recognized(self):
        for text in ('EVENT', 'event', 'eni', 'vent', 'EVENT T2'):
            self.assertTrue(es.is_stage_anchor(text), text)
        for text in ('CLEAR', 'STAGE LIST', '加成奖励妮姬', '1-12', 'ACTIVE'):
            self.assertFalse(es.is_stage_anchor(text), text)


class TestEventStagePipeline(unittest.TestCase):
    STRIP = Box(950, 0, 729, 1440, confidence=1, name='list')
    ANNOTATED = Box(950, 342, 729, 867, confidence=1, name='list')

    def _recorder(self, blocks):
        calls = []

        def ocr_region(box):
            calls.append(box)
            return blocks

        return ocr_region, calls

    def test_ocr_blocks_runs_whole_region_and_row_tiles(self):
        ocr_region, calls = self._recorder([])
        self.assertEqual([], es._ocr_blocks(ocr_region, self.STRIP, 1.0))
        tile = round(es.ROW_PITCH_AT_REF * es.OCR_TILE_ROWS)
        self.assertEqual(4, len(calls))
        self.assertEqual((950, 0, 729, 1440), (calls[0].x, calls[0].y, calls[0].width, calls[0].height))
        for box in calls[1:]:
            self.assertLessEqual(box.height, tile)
            self.assertLessEqual(max(box.width, box.height), ocr_scale.TILE_LIMIT)
            self.assertGreaterEqual(box.y, self.STRIP.y)
            self.assertLessEqual(box.y + box.height, self.STRIP.y + self.STRIP.height)
        self.assertEqual([0, tile - 120, 2 * (tile - 120)], [box.y for box in calls[1:]])
        self.assertGreater(calls[2].y, calls[1].y)
        self.assertLess(calls[2].y, calls[1].y + calls[1].height)

    def test_ocr_blocks_keeps_single_call_when_region_not_taller_than_tile(self):
        short = Box(950, 342, 729, 600, confidence=1, name='list')
        ocr_region, calls = self._recorder([])
        es._ocr_blocks(ocr_region, short, 1.0)
        self.assertEqual(1, len(calls))

    def test_ocr_upscale_fills_detector_limit_below_reference_resolution(self):
        self.assertEqual(1.0, ocr_scale.upscale(Box(0, 0, 729, 1440), 1.0))
        self.assertEqual(1.0, ocr_scale.upscale(Box(0, 0, 456, 450), 1.25))
        self.assertEqual(ocr_scale.UPSCALE_MAX, ocr_scale.upscale(Box(0, 0, 456, 450), 0.625))
        self.assertAlmostEqual(ocr_scale.TILE_LIMIT / 729, ocr_scale.upscale(Box(0, 0, 729, 720), 0.75), delta=1e-6)
        self.assertEqual(ocr_scale.UPSCALE_MAX, ocr_scale.upscale(Box(0, 0, 1, 1), 0.625))

    def test_to_block_maps_upscaled_crop_back_to_full_frame(self):
        item = Box(20, 40, 10, 20, confidence=0.9, name='1-06')
        block = es.to_block(item, Box(100, 200, 400, 400, confidence=1, name='tile'), 2.0)
        self.assertEqual((110, 220, 115, 230), (block.x1, block.y1, block.x2, block.y2))

    def test_dedup_blocks_keeps_highest_score_per_row(self):
        blocks = [es.Block(text='1-06', score=0.70, x1=1200, y1=400, x2=1300, y2=440),
                  es.Block(text='EVENT V1O6', score=0.96, x1=1200, y1=405, x2=1300, y2=445),
                  es.Block(text='CLEAR', score=0.80, x1=1200, y1=500, x2=1300, y2=540),
                  es.Block(text='CLEAR', score=0.91, x1=1200, y1=498, x2=1300, y2=538)]
        kept = es._dedup_blocks(blocks, 1.0)
        self.assertEqual([0.96, 0.91], sorted((block.score for block in kept), reverse=True))

    def test_dedup_blocks_keeps_conflicting_readings_of_one_row(self):
        blocks = [es.Block(text='16', score=0.99, x1=1010, y1=548, x2=1070, y2=588),
                  es.Block(text='EVENT 1-6', score=0.94, x1=846, y1=545, x2=1018, y2=585)]
        kept = es._dedup_blocks(blocks, 1.0)
        self.assertEqual(['16', 'EVENT 1-6'], sorted(block.text for block in kept))

    def test_dedup_tolerance_follows_resolution_scale(self):
        blocks = [es.Block(text='1-06', score=0.70, x1=600, y1=200, x2=650, y2=220),
                  es.Block(text='1-06', score=0.96, x1=600, y1=212, x2=650, y2=232)]
        self.assertEqual(1, len(es._dedup_blocks(blocks, 0.5)))

    def test_read_rows_skips_slice_when_numbers_sufficient(self):
        numbers = [es.Block(text=f'EVENT V1-0{index + 1}', score=0.9, x1=1200, y1=400 + index * 120,
                            x2=1260, y2=440 + index * 120) for index in range(7)]
        ocr_region, calls = self._recorder(numbers)
        rows, notes = es.read_rows(ocr_region, self.ANNOTATED, 1440, 1.0)
        self.assertEqual(3, len(calls))
        self.assertFalse(any('切片补扫' in note for note in notes))
        self.assertEqual([f'1-{index:02d}' for index in range(1, 8)], [row.stage_id for row in rows])

    def test_stage_blocks_slices_bands_when_anchors_exceed_numbers(self):
        list_box = Box(950, 342, 729, 600, confidence=1, name='list')
        listed = [es.Block(text='1-12', score=0.9, x1=1200, y1=1100, x2=1260, y2=1140),
                  es.Block(text='eni', score=0.83, x1=1200, y1=400, x2=1230, y2=420),
                  es.Block(text='eni', score=0.86, x1=1200, y1=520, x2=1230, y2=540),
                  es.Block(text='vent', score=0.93, x1=1200, y1=640, x2=1240, y2=660)]
        sliced = es.Block(text='EVENT V1-04', score=0.92, x1=1200, y1=580, x2=1260, y2=620)
        calls = []

        def ocr_region(box):
            calls.append(box)
            return listed if len(calls) == 1 else [sliced]

        notes = []
        blocks = es._stage_blocks(ocr_region, list_box, 1440, 1.0, notes)
        self.assertEqual(4, len(calls))
        for band in calls[1:]:
            self.assertGreaterEqual(band.x, list_box.x)
            self.assertLessEqual(band.x + band.width, list_box.x + list_box.width)
        self.assertIn('EVENT V1-04', [block.text for block in blocks])
        self.assertEqual(2, len(notes))
        self.assertIn('列表区 OCR 4 块', notes[0])
        self.assertIn('按行锚点切片补扫', notes[1])

    def test_repeated_numbers_do_not_mask_uncovered_anchor(self):
        listed = [_block('1-06', y=380), _block('1-06', y=382), _block('EVENT', y=500)]
        calls = []

        def read(box):
            calls.append(box)
            return listed if len(calls) == 1 else [_block('1-07', y=500)]

        blocks = es._stage_blocks(read, Box(950, 340, 729, 600), 1440, 1, [])
        self.assertEqual(2, len(calls))
        self.assertEqual(520, calls[1].y + calls[1].height / 2)
        self.assertEqual(['1-06', '1-07'], [r.stage_id for r in es.parse(blocks)])

    def test_sparse_list_rechecks_ambiguous_first_number(self):
        read, calls = self._recorder([_block('1-1', y=400, score=0.83)])
        rows = es._parse_rows(read, self.STRIP, [_block('11', y=400)], 1440, 1, [])
        self.assertEqual(['1-01'], [r.stage_id for r in rows])
        self.assertEqual(0, calls[0].y)
        self.assertEqual(self.STRIP.width, calls[0].width)

    def test_stage_blocks_uniform_slice_without_anchors_or_numbers(self):
        list_box = Box(950, 342, 729, 600, confidence=1, name='list')
        locked = [es.Block(text='Access Denied', score=0.9, x1=1200, y1=400, x2=1500, y2=430),
                  es.Block(text='Access Denied', score=0.9, x1=1200, y1=520, x2=1500, y2=550)]
        sliced = es.Block(text='EVENT V1-04', score=0.92, x1=1200, y1=360, x2=1260, y2=400)
        calls = []

        def ocr_region(box):
            calls.append(box)
            return locked if len(calls) == 1 else [sliced]

        expected_height = es.band_height(es.row_pitch_fallback(1.0))
        notes = []
        blocks = es._stage_blocks(ocr_region, list_box, 1440, 1.0, notes)
        self.assertGreater(len(calls), 1)
        for band in calls[1:]:
            self.assertEqual(list_box.x, band.x)
            self.assertEqual(list_box.width, band.width)
            self.assertEqual(expected_height, band.height)
            self.assertEqual(0, band.height % es.BAND_HEIGHT_STEP)
            self.assertGreaterEqual(band.y, 0)
            self.assertLess(band.y, list_box.y + list_box.height)
        self.assertIn('EVENT V1-04', [block.text for block in blocks])
        self.assertIn('无行锚点', notes[-1])

    def test_tail_band_starts_below_last_recognized_row(self):
        rows = es.parse([_block('1-06', y=400), _block('1-07', y=520)], list_box=(950, 342, 729, 867))
        band = es.tail_band(rows, (950, 342, 729, 867), 1440)
        self.assertEqual((950, 600, 729, 608), (band.x, band.y, band.width, band.height))
        self.assertEqual(0, band.height % es.BAND_HEIGHT_STEP)

    def test_tail_band_absent_when_no_room_or_last_stage(self):
        list_box = (950, 342, 729, 867)
        self.assertIsNone(es.tail_band([], list_box, 1440))
        last = es.parse([_block('1-16', y=400)], list_box=list_box)
        self.assertIsNone(es.tail_band(last, list_box, 1440))
        bottom = es.parse([_block('1-06', y=1190)], list_box=list_box)
        self.assertIsNone(es.tail_band(bottom, list_box, 1440))

    def test_parse_rows_repairs_sequence_gap_and_tail(self):
        listed = [es.Block(text='1-06', score=0.95, x1=1200, y1=400, x2=1260, y2=440),
                  es.Block(text='1-07', score=0.95, x1=1200, y1=520, x2=1260, y2=560),
                  es.Block(text='1-09', score=0.95, x1=1200, y1=760, x2=1260, y2=800)]
        repaired = es.Block(text='1-08', score=0.9, x1=1200, y1=640, x2=1260, y2=680)
        ocr_region, calls = self._recorder([repaired])
        notes = []
        rows = es._parse_rows(ocr_region, self.ANNOTATED, listed, 1440, 1.0, notes)
        self.assertEqual(['1-06', '1-07', '1-08', '1-09'], [row.stage_id for row in rows])
        self.assertEqual(2, len(calls))
        band = calls[0]
        self.assertLess(band.y, 660)
        self.assertGreater(band.y + band.height, 660)
        self.assertEqual(840, calls[1].y)
        self.assertEqual(0, calls[1].height % es.BAND_HEIGHT_STEP)
        self.assertIn('缺失行补扫 2 处', notes[0])

    def test_parse_rows_skips_reparse_when_repair_finds_nothing(self):
        listed = [es.Block(text='1-06', score=0.95, x1=1200, y1=400, x2=1260, y2=440),
                  es.Block(text='1-07', score=0.95, x1=1200, y1=520, x2=1260, y2=560)]
        ocr_region, calls = self._recorder([])
        notes = []
        with patch.object(es, 'parse', wraps=es.parse) as parse_mock:
            rows = es._parse_rows(ocr_region, self.ANNOTATED, listed, 1440, 1.0, notes)
        self.assertEqual(['1-06', '1-07'], [row.stage_id for row in rows])
        self.assertEqual(1, len(calls))
        self.assertIn('缺失行补扫 1 处', notes[0])
        self.assertEqual(1, parse_mock.call_count)

    def test_read_rows_replays_fixture_list_layer(self):
        name = '09'
        with open(os.path.join(FIXTURES, f'{name}.json'), encoding='utf-8') as fh:
            data = json.load(fh)
        scale = min(data['size'][0] / 2560, data['size'][1] / 1440)
        ocr_region, calls = self._recorder([es.Block.from_dict(item) for item in data['list']])
        rows, _ = es.read_rows(ocr_region, Box(*data['list_box'], confidence=1, name='list'),
                               data['size'][1], scale)
        self.assertGreaterEqual(len(calls), 1)
        self.assertEqual(TestEventStageFixtures.LIST_EXPECTED[name], [row.stage_id for row in rows])


    def test_parse_returns_rows_without_status(self):
        rows = es.parse([_block('1-04', y=400)])
        self.assertEqual(('stage_id', 'box', 'source'), tuple(rows[0].__dataclass_fields__))
        for name in ('match_status', 'has_clear_mark', 'is_anchor', 'progress_target'):
            self.assertFalse(hasattr(es, name), name)
        self.assertFalse(hasattr(es, 'STATUS_AVAILABLE'))

    def test_ocr_tiles_split_region_by_row_pitch_with_overlap(self):
        rects = es.ocr_tiles(950, 0, 729, 1440, es.ocr_tile_overlap(1.0), 1.0)
        tile = es.ROW_PITCH_AT_REF * es.OCR_TILE_ROWS
        self.assertEqual([(950, 0, 729, tile), (950, tile - 120, 729, tile), (950, 2 * (tile - 120), 729, 240)], rects)
        for x, _y, width, height in rects:
            self.assertEqual(950, x)
            self.assertEqual(729, width)
            self.assertLessEqual(max(width, height), ocr_scale.TILE_LIMIT)
        self.assertLess(rects[1][1], rects[0][1] + rects[0][3])
        self.assertEqual(1440, rects[-1][1] + rects[-1][3])

    def test_ocr_tiles_splits_both_axes_when_wide(self):
        rects = es.ocr_tiles(0, 0, 2000, 1440, es.ocr_tile_overlap(1.0), 1.0)
        self.assertEqual(9, len(rects))
        for x, y, width, height in rects:
            self.assertLessEqual(max(width, height), ocr_scale.TILE_LIMIT)
            self.assertLessEqual(x + width, 2000)
            self.assertLessEqual(y + height, 1440)
        self.assertIn((1680, 1200, 320, 240), rects)

    def test_ocr_tiles_keeps_region_not_taller_than_tile(self):
        self.assertEqual([(950, 342, 729, 600)], es.ocr_tiles(950, 342, 729, 600, es.ocr_tile_overlap(1.0), 1.0))

    def test_ocr_tile_overlap_follows_scale(self):
        self.assertEqual(es.ROW_PITCH_AT_REF, es.ocr_tile_overlap(1.0))
        self.assertEqual(int(es.ROW_PITCH_AT_REF * 0.5), es.ocr_tile_overlap(0.5))
        self.assertEqual(es.ROW_PITCH_AT_REF, es.ocr_tile_overlap(0.0))


if __name__ == '__main__':
    unittest.main()
