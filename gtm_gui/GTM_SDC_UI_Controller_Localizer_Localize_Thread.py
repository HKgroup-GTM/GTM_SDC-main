#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Background (QThread) runner for Report Location in the Localizer tab, so the GUI stays responsive.
All communication with the window goes through Qt signals.
"""

import traceback

from PyQt5.QtCore import QThread, pyqtSignal

import GTM_SDC_UI_Controller_Localizer_Localize_Backend as localize_backend


class LocalizeThread(QThread):

    log_signal = pyqtSignal(str)
    progress_signal = pyqtSignal(int, int, str)  # step, total steps, text
    finished_signal = pyqtSignal(dict)
    failed_signal = pyqtSignal(str)

    def __init__(self, trigger_output_path, plot_style=localize_backend.DEFAULT_PLOT_STYLE, parent=None):
        super().__init__(parent)
        self.trigger_output_path = trigger_output_path
        self.plot_style = plot_style
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            self.log_signal.emit(f'Trigger output: {self.trigger_output_path}')
            result = localize_backend.run_localization(
                self.trigger_output_path,
                plot_style=self.plot_style,
                log=self.log_signal.emit,
                progress=self.progress_signal.emit,
                is_cancelled=lambda: self._cancel,
            )
            self.finished_signal.emit(result)

        except localize_backend.LocalizationError as error:
            self.failed_signal.emit(str(error))
        except Exception as error:  # report anything else instead of crashing the GUI
            self.log_signal.emit(traceback.format_exc())
            self.failed_signal.emit(f'{type(error).__name__}: {error}')
