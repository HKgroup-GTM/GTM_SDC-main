#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Background (QThread) runner for Find Trigger in the Localizer tab, so the GUI stays responsive.
All communication with the window goes through Qt signals.
"""

import traceback

from PyQt5.QtCore import QThread, pyqtSignal

import GTM_SDC_UI_Controller_Localizer_Find_Backend as find_backend


class TriggerThread(QThread):

    log_signal = pyqtSignal(str)
    progress_signal = pyqtSignal(int, int, str)  # step, total steps, text
    finished_signal = pyqtSignal(dict)
    failed_signal = pyqtSignal(str)

    def __init__(self, input_path, out_dir, p_value, main_energy_band, time_slice=None,
                 plot_style=find_backend.DEFAULT_PLOT_STYLE, parent=None):
        super().__init__(parent)
        self.input_path = input_path
        self.out_dir = out_dir
        self.p_value = p_value
        self.main_energy_band = main_energy_band
        self.time_slice = time_slice
        self.plot_style = plot_style
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            self.log_signal.emit(f'Input file: {self.input_path}')
            self.log_signal.emit(f'Threshold p-value: {self.p_value}, '
                                 f'main energy band: {self.main_energy_band[0]:g}-{self.main_energy_band[1]:g} keV')
            df = find_backend.load_events(self.input_path)
            if self.time_slice is not None:
                df = find_backend.slice_time(df, *self.time_slice)
                self.log_signal.emit(f'Time slice: {self.time_slice[0]:g} to {self.time_slice[1]:g} s '
                                     f'({len(df)} rows kept)')
            sensor_time, sensor_energy = find_backend.split_detectors(df)

            year = find_backend.year_from_filename(self.input_path)
            if year is None:
                self.log_signal.emit('[WARNING] No year found in the file name; Trigger UTC is written without a year.')

            result = find_backend.run_trigger(
                sensor_time, sensor_energy,
                out_dir=self.out_dir,
                file_tag=find_backend.output_tag(self.input_path, self.main_energy_band, self.time_slice),
                p_value=self.p_value,
                main_energy_band=self.main_energy_band,
                plot_style=self.plot_style,
                utc_func=find_backend.make_utc_func(df, year),
                attitude_func=find_backend.make_attitude_func(df),
                log=self.log_signal.emit,
                progress=self.progress_signal.emit,
                is_cancelled=lambda: self._cancel,
            )
            result.pop('trigger_output', None)  # keep the signal payload small
            self.finished_signal.emit(result)

        except find_backend.TriggerError as error:
            self.failed_signal.emit(str(error))
        except Exception as error:  # report anything else instead of crashing the GUI
            self.log_signal.emit(traceback.format_exc())
            self.failed_signal.emit(f'{type(error).__name__}: {error}')
