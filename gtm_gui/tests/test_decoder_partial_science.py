"""Native VC3 recovery: exact tail lengths, record validity and restart isolation."""

from contextlib import redirect_stdout
import csv
from io import StringIO
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from GTM_Decoder_Continuous import inspect_vc3, prepare_decode_inputs
from GTM_SDC_UI_Controller_Decoder_Thread_C import c_decoder


ROOT = Path(__file__).resolve().parents[1]
EXTENSION = {'Windows': 'dll', 'Linux': 'so', 'Darwin': 'dylib'}[platform.system()]


def sync(module=0, pps=7):
    data = bytearray(45)
    data[0] = 0xca
    data[1:3] = ((module << 15) | pps).to_bytes(2, 'big')
    data[3] = 9
    data[4:6] = (232).to_bytes(2, 'big')
    data[6] = 1
    data[-3:] = b'\xf2\xf5\xfa'
    return bytes(data)


def event_time(value=11):
    return (0x800000 | value).to_bytes(3, 'big')


def adc(value, module=0):
    return bytes((0x40 | (module << 5), (value >> 8) & 0x3f, value & 0xff))


def payload(prefix=b'', fill=None):
    fill = event_time() if fill is None else fill
    assert len(prefix) <= 1104 and len(prefix) % 3 == 0
    return prefix + fill * ((1104 - len(prefix)) // 3)


def stream(frame_count, module=0, first=None, tail=None, overrides=None):
    size = frame_count * 1105
    count = (size + 1109) // 1110
    bodies = [payload() for _ in range(count)]
    bodies[0] = payload(sync(module) + event_time() + adc(100, module)) if first is None else first
    if tail is not None:
        bodies[-1] = tail
    for index, body in (overrides or {}).items():
        bodies[index] = body
    packets = b''.join(bytes((0x88, 0x55 if module == 0 else 0xaa, 0, i % 256, 4, 0x4f)) + body
                       for i, body in enumerate(bodies))
    frames = []
    for i in range(frame_count):
        pointer = (-i * 1105) % 1110
        pointer = pointer if pointer < 1105 else 0x7ff
        header = b'\x08\x27\x00' + bytes((i % 256,)) + (0x1800 | pointer).to_bytes(2, 'big')
        frames.append(b'\x1a\xcf\xfc\x1d' + header + packets[i * 1105:(i + 1) * 1105] + bytes(164))
    return b''.join(frames)


@unittest.skipUnless((ROOT / ('GTM_Decoder_Main.' + EXTENSION)).exists(), 'build native decoder first')
class PartialScienceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    def decode(self, data, name='sample', recover=True, export=3):
        path = self.folder / (name + '.vc3')
        path.write_bytes(data)
        messages = StringIO()
        with redirect_stdout(messages):
            pointer = c_decoder(str(path), 1, 2, export, 0, recover_partial=recover)
        self.assertEqual(pointer, len(data))
        self.assertEqual(path.read_bytes(), data, 'Original input must remain unchanged')
        rows = []
        if export in (2, 3):
            with Path(str(path) + '_science_pipeline.csv').open() as source:
                rows = list(csv.DictReader(source, delimiter=';'))
        return path, rows, messages.getvalue()

    def test_505_and_780_byte_tails_recover_master_and_slave(self):
        for frames, size in ((121, 505), (66, 780)):
            for module in (0, 1):
                with self.subTest(size=size, module=module):
                    data = stream(frames, module, tail=payload(adc(200, module) + event_time(22) + adc(201, module)))
                    path, rows, messages = self.decode(data, f'tail{size}_module{module}')
                    self.assertEqual(len(inspect_vc3(path).tail), size)
                    self.assertEqual([int(row['ADC']) for row in rows], [100, 200, 201])
                    self.assertEqual([int(row['Fine Time']) for row in rows], [11, 11, 22])
                    self.assertEqual({row['GTM ID'] for row in rows}, {str(module)})
                    self.assertEqual({row['PPS'] for row in rows}, {'7'})
                    self.assertIn(f'{size} bytes; 2 ADC records recovered', messages)
                    self.assertIn(f'{(size - 6) % 3} trailing data bytes not decoded', messages)
                    self.assertEqual(Path(str(path) + '_science_raw.txt').read_text().count('event  adc: 1;'), 3)

    def test_truncated_adc_is_not_padded_or_exported(self):
        # 499 data bytes survive: 498 bytes of complete time words, then only
        # the first byte of an ADC record. It must not become a fabricated hit.
        tail = payload(event_time() * 166 + adc(999))
        _, rows, messages = self.decode(stream(121, tail=tail))
        self.assertEqual([row['ADC'] for row in rows], ['100'])
        self.assertIn('0 ADC records recovered', messages)
        self.assertIn('1 trailing data bytes not decoded', messages)

    def test_no_sync_does_not_invent_time_or_adc(self):
        _, rows, messages = self.decode(stream(121, first=payload(), tail=payload(event_time(22) + adc(200))))
        self.assertEqual(rows, [])
        self.assertIn('166 complete 3-byte units skipped', messages)

    def test_new_sync_requires_new_event_time(self):
        tail = payload(sync(pps=8) + adc(200) + event_time(22) + adc(201))
        _, rows, messages = self.decode(stream(121, tail=tail))
        self.assertEqual([row['ADC'] for row in rows], ['100', '201'])
        self.assertEqual(rows[-1]['PPS'], '8')
        self.assertEqual(rows[-1]['Fine Time'], '22')
        self.assertIn('1 complete 3-byte units skipped', messages)

    def test_invalid_sync_cannot_supply_context_for_recovery(self):
        invalid = sync(pps=8)[:-3] + bytes(3)
        _, rows, messages = self.decode(stream(121, tail=payload(invalid + event_time(22) + adc(200))))
        self.assertEqual([row['ADC'] for row in rows], ['100'])
        self.assertIn('0 ADC records recovered', messages)

    def test_partial_packet_cannot_borrow_other_modules_sync(self):
        data = bytearray(stream(121, tail=payload(adc(200, 1))))
        # Last packet starts inside the last VC3 frame; change only its module.
        packet_offset = 120 * 1110
        frame, offset = divmod(packet_offset, 1105)
        data[frame * 1279 + 10 + offset + 1] = 0xaa
        _, rows, messages = self.decode(bytes(data))
        self.assertEqual([row['ADC'] for row in rows], ['100'])
        self.assertIn('0 ADC records recovered', messages)

    def test_adc_module_mismatch_is_not_exported(self):
        _, rows, messages = self.decode(stream(121, tail=payload(adc(200, 1) + adc(201))))
        self.assertEqual([row['ADC'] for row in rows], ['100', '201'])
        self.assertIn('1 complete 3-byte units skipped', messages)

    def test_incomplete_sync_keeps_preceding_hits_only(self):
        # Start a new sync with 13 bytes left; only its first 12 form full words.
        tail = payload(adc(200) + event_time() * 161 + sync(pps=8))
        _, rows, messages = self.decode(stream(121, tail=tail))
        self.assertEqual([row['ADC'] for row in rows], ['100', '200'])
        self.assertIn('master 12 bytes, slave 0 bytes', messages)

    def test_sync_can_span_complete_packet_and_partial_packet(self):
        for module in (0, 1):
            with self.subTest(module=module):
                record = sync(module, pps=55)
                previous = event_time() * 358 + record[:30]
                tail = payload(record[30:] + event_time(33) + adc(203, module))
                _, rows, messages = self.decode(stream(121, module, tail=tail, overrides={119: previous}), f'span{module}')
                self.assertEqual([row['ADC'] for row in rows], ['100', '203'])
                self.assertEqual(rows[-1]['PPS'], '55')
                self.assertEqual(rows[-1]['Fine Time'], '33')
                self.assertIn('1 ADC records recovered', messages)

    def test_incomplete_header_is_reported_without_parsing(self):
        _, rows, messages = self.decode(stream(221))
        self.assertEqual([row['ADC'] for row in rows], ['100'])
        self.assertIn('5 bytes not decoded (incomplete 6-byte header)', messages)

    def test_bad_partial_length_is_not_decoded(self):
        data = bytearray(stream(121, tail=payload(adc(200))))
        frame, offset = divmod(120 * 1110 + 5, 1105)
        data[frame * 1279 + 10 + offset] ^= 1
        _, rows, messages = self.decode(bytes(data))
        self.assertEqual([row['ADC'] for row in rows], ['100'])
        self.assertIn('invalid header or declared length', messages)

    def test_polling_does_not_finalize_partial_packet(self):
        _, rows, messages = self.decode(stream(121, tail=payload(adc(200))), recover=False)
        self.assertEqual([row['ADC'] for row in rows], ['100'])
        self.assertIn('505 bytes not decoded (live input or read-limit boundary)', messages)

    def test_read_limit_is_not_mistaken_for_end_of_input(self):
        path = self.folder / 'limited.vc3'
        path.write_bytes(stream(122, overrides={120: payload(adc(200))}))
        # Use a separate process, as in the GUI, but lower the native read limit
        # to expose a 505-byte fragment before the true end of this input.
        script = '''
import ctypes
from pathlib import Path
import sys
from GTM_SDC_UI_Controller_Decoder_Thread_C import _native_decoder
library = ctypes.CDLL(str(Path(sys.argv[1]).resolve()))
ctypes.c_size_t.in_dll(library, 'max_input_binary_buffer_size').value = 121 * 1279
assert _native_decoder(sys.argv[2], 1, 2, 2, 0) == 121 * 1279
'''
        result = subprocess.run([sys.executable, '-B', '-c', script,
                                 str(ROOT / ('libheader.' + EXTENSION)), str(path)],
                                cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('505 bytes not decoded (live input or read-limit boundary)', result.stdout)
        with Path(str(path) + '_science_pipeline.csv').open() as source:
            rows = list(csv.DictReader(source, delimiter=';'))
        self.assertEqual([row['ADC'] for row in rows], ['100'])

    def test_complete_packet_output_unchanged_when_recovery_enabled(self):
        data = stream(222)  # 221 complete packets, no tail.
        recovered, rows, messages = self.decode(data, 'recovery')
        original, expected, _ = self.decode(data, 'original', recover=False)
        self.assertEqual(rows, expected)
        self.assertNotIn('Partial science packet:', messages)
        for suffix in ('_science_raw.txt', '_science_pipeline.csv'):
            self.assertEqual(Path(str(recovered) + suffix).read_bytes(), Path(str(original) + suffix).read_bytes())

    def test_raw_only_and_pipeline_only_recovery(self):
        for export in (1, 2):
            with self.subTest(export=export):
                path, rows, messages = self.decode(stream(121, tail=payload(adc(200))), f'export{export}', export=export)
                self.assertIn('1 ADC records recovered', messages)
                if export == 1:
                    self.assertFalse(Path(str(path) + '_science_pipeline.csv').exists())
                    self.assertEqual(Path(str(path) + '_science_raw.txt').read_text().count('event  adc: 1;'), 2)
                else:
                    self.assertEqual([row['ADC'] for row in rows], ['100', '200'])
                    self.assertFalse(Path(str(path) + '_science_raw.txt').exists())

    def test_restart_segments_recover_independently(self):
        first = stream(121, tail=payload(adc(200)))
        second = stream(66, first=payload(sync(pps=88) + event_time(44) + adc(300)),
                        tail=payload(event_time(44) + adc(400)))
        path = self.folder / 'restart.vc3'
        path.write_bytes(first + second)
        with prepare_decode_inputs([str(path)], True, 1, 2, lambda message: None) as jobs:
            self.assertEqual(len(jobs), 2)
            for index, job in enumerate(jobs):
                with redirect_stdout(StringIO()):
                    c_decoder(job.input_path, 1, 2, 2, 0)
                job.publish_outputs()
                with Path(job.output_prefix + '_science_pipeline.csv').open() as source:
                    rows = list(csv.DictReader(source, delimiter=';'))
                self.assertEqual([row['ADC'] for row in rows], [['100', '200'], ['300', '400']][index])
                self.assertEqual({row['PPS'] for row in rows}, [{'7'}, {'88'}][index])
        self.assertEqual(path.read_bytes(), first + second)


if __name__ == '__main__':
    unittest.main()
