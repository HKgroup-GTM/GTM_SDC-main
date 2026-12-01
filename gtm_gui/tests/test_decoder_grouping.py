"""Regression coverage for single-module grouping and decoder diagnostics."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from GTM_SDC_UI_Controller_Decoder_Thread import UiDecoderThread


class DecoderGroupingTests(unittest.TestCase):
    def setUp(self):
        self.worker = UiDecoderThread(SimpleNamespace(ui=SimpleNamespace()))

    def test_sync_plot_with_both_one_or_no_modules(self):
        columns = ['GTM ID', 'Day of Year', 'Hour', 'Minute', 'Second',
                   'Sequence Number', 'Temperature', 'PPS', 'X', 'Y', 'Z',
                   'Q1', 'Q2', 'Q3', 'Q4', 'Fine Time']
        master, slave, curves = [], [], []
        self.worker.decoder_thread_plot_master_sync.connect(master.append)
        self.worker.decoder_thread_plot_slave_sync.connect(slave.append)
        self.worker.decoder_thread_plot_light_curve.connect(curves.append)
        for modules in ([0, 1], [0], [1], []):
            with self.subTest(modules=modules):
                rows = []
                for module in modules:
                    for pps in (10, 10, 11):
                        row = dict.fromkeys(columns, 0)
                        row.update({'GTM ID': module, 'Day of Year': 232,
                                    'Hour': 1, 'PPS': pps})
                        rows.append(row)
                self.worker.decoder_plot_sync_data(pd.DataFrame(rows, columns=columns))
                for module, messages in ((0, master), (1, slave)):
                    expected_rows = 3 if module in modules else 0
                    self.assertEqual(len(messages[-1][1]), expected_rows)
                    for values in messages[-1][2:]:
                        self.assertEqual(len(values), expected_rows)
                    if expected_rows:
                        np.testing.assert_allclose(messages[-1][1], [232 + 1 / 24] * expected_rows)
                    np.testing.assert_array_equal(curves[-1][module], [10, 11] if expected_rows else [])
                    np.testing.assert_array_equal(curves[-1][module + 2], [2, 1] if expected_rows else [])

    def test_error_reports_exception_type_and_traceback(self):
        errors = []
        self.worker.decoder_thread_error_signal.connect(errors.append)
        output, trace = StringIO(), StringIO()
        with patch.object(self.worker, 'decoder_start', side_effect=KeyError((0,))):
            with redirect_stdout(output), redirect_stderr(trace):
                self.worker.run()
        self.assertEqual(errors, ['KeyError: (0,)'])
        self.assertIn('Error: Decoder: KeyError: (0,)', output.getvalue())
        self.assertIn('Traceback (most recent call last)', trace.getvalue())
        self.assertIn('KeyError: (0,)', trace.getvalue())


if __name__ == '__main__':
    unittest.main()
