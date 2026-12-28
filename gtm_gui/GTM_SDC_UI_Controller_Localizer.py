#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Created on Thu Oct 5 15:40 2023

@author: jasonpbu
"""

import os

import pyqtgraph as pg
from PyQt5 import QtCore, QtGui, QtWidgets
from PyQt5.QtWidgets import QFileDialog

from GTM_SDC_UI_Controller_Localizer_Find_Backend import *
import GTM_SDC_UI_Controller_Localizer_Find_Backend as find_backend
from GTM_SDC_UI_Controller_Localizer_Find_Thread import TriggerThread
import GTM_SDC_UI_Controller_Localizer_Localize_Backend as localize_backend
from GTM_SDC_UI_Controller_Localizer_Localize_Thread import LocalizeThread

# Fallback output folder for Find Trigger. Inputs under level_1/<sub>/
# are written to level_2/<sub>/ instead, see find_backend.output_dir_for().
OUTPUT_DIR = os.path.join('..', 'level_2')

class UiLocalizer(object):
    
    def __init__(self):
        pass

    ### localizer_setup ###

    def find_setup(self):
        """Call once after setupUi(): adds the new widgets and re-arranges the
        Find Trigger box (geometry only; GTM_SDC_UI.py is left unchanged)."""
        ui = self.ui
        font = _ui_font()

        # Make the Find Trigger box taller and move Report Location down accordingly
        extra = 44
        ui.find_group.setGeometry(QtCore.QRect(20, 10, 461, 391 + extra))
        ui.localizer_line.setGeometry(QtCore.QRect(20, 400 + extra, 450, 16))
        ui.localize_group.setGeometry(QtCore.QRect(20, 420 + extra, 450, 210))

        # Row under the Slice Time / Slice Energy boxes
        # left: plot style, right: main energy band check box
        self.find_plot_style_widget = QtWidgets.QWidget(ui.find_group)
        self.find_plot_style_widget.setGeometry(QtCore.QRect(20, 276, 200, 26))
        row = QtWidgets.QHBoxLayout(self.find_plot_style_widget)
        row.setContentsMargins(0, 0, 0, 0)
        plot_label = QtWidgets.QLabel('Plot:')
        self.find_plot_light_radio = QtWidgets.QRadioButton('Light')
        self.find_plot_dark_radio = QtWidgets.QRadioButton('Dark')
        for widget in (plot_label, self.find_plot_light_radio, self.find_plot_dark_radio):
            widget.setFont(font)
            row.addWidget(widget)
        row.addStretch()
        self.find_plot_light_radio.setToolTip('Output figures with a white background')
        self.find_plot_dark_radio.setToolTip('Output figures with a black background')
        (self.find_plot_light_radio if find_backend.DEFAULT_PLOT_STYLE == 'light'
         else self.find_plot_dark_radio).setChecked(True)

        lo, hi = find_backend.DEFAULT_MAIN_ENERGY_BAND
        self.find_main_band_check_box = QtWidgets.QCheckBox(f'Main band {lo:g}-{hi:g} keV', ui.find_group)
        self.find_main_band_check_box.setFont(font)
        self.find_main_band_check_box.setGeometry(QtCore.QRect(230, 276, 221, 26))
        self.find_main_band_check_box.setToolTip(
            'Checked: trigger search uses the default main energy band.\n'
            'Unchecked: Slice Energy Min/Max is used as the main energy band.')
        self.find_main_band_check_box.setChecked(True)
        self.find_main_band_check_box.setEnabled(False)  # enabled once a file is loaded
        self.find_main_band_check_box.toggled.connect(self.find_main_band_toggled)

        ui.find_line_2.setGeometry(QtCore.QRect(10, 306, 430, 16))

        # Bottom 2 x 2 grid: [Threshold P-value | Search GRB!] / [Preview | Show Output Plots]
        ui.Threshold_P_Value_label.setText('Threshold\nP-value:')
        ui.Threshold_P_Value_label.setFont(font)
        ui.Threshold_P_Value_line.setFont(font)
        ui.Threshold_P_Value_line.setMinimumHeight(32)
        ui.gridLayoutWidget_3.setGeometry(QtCore.QRect(20, 322, 200, 48))
        ui.find_search_grb_button.setGeometry(QtCore.QRect(240, 326, 200, 40))
        ui.find_preview_lc_button.setGeometry(QtCore.QRect(20, 380, 200, 40))

        self.find_show_plots_button = QtWidgets.QPushButton('Show Output Plots', ui.find_group)
        self.find_show_plots_button.setFont(font)
        self.find_show_plots_button.setGeometry(QtCore.QRect(240, 380, 200, 40))
        self.find_show_plots_button.setToolTip('Show the background fit and the cumulative light curve '
                                               'of the last Search GRB! run')
        self.find_show_plots_button.setEnabled(False)  # enabled after a successful search
        self.find_show_plots_button.clicked.connect(self.find_show_plots)

        for widget in (self.find_plot_style_widget, self.find_main_band_check_box, self.find_show_plots_button):
            widget.show()

        self.find_trigger_thread = None
        self.find_result_window = None
        self.find_plot_window = None
        self.find_last_plot_paths = {}
        # last successful run: its inputs (run key) and result, to re-show it without recomputing
        self.find_last_run_key = None
        self.find_last_result = None

    def localize_setup(self):
        """Call once after find_setup(): adds the plot style and Show Location Plots
        widgets to the Report Location box (geometry only; GTM_SDC_UI.py is left unchanged)."""
        ui = self.ui
        font = _ui_font()

        # [Input GRB's Trigger Info.] / file name / line / [Plot: Light Dark] / [Localize GRB! | Show Location Plots]
        ui.localize_input_file_button.setGeometry(QtCore.QRect(100, 32, 250, 36))
        ui.localize_input_file_text.setGeometry(QtCore.QRect(10, 74, 430, 40))
        ui.localize_line.setGeometry(QtCore.QRect(10, 116, 430, 16))

        self.localize_plot_style_widget = QtWidgets.QWidget(ui.localize_group)
        self.localize_plot_style_widget.setGeometry(QtCore.QRect(20, 132, 200, 26))
        row = QtWidgets.QHBoxLayout(self.localize_plot_style_widget)
        row.setContentsMargins(0, 0, 0, 0)
        plot_label = QtWidgets.QLabel('Plot:')
        self.localize_plot_light_radio = QtWidgets.QRadioButton('Light')
        self.localize_plot_dark_radio = QtWidgets.QRadioButton('Dark')
        for widget in (plot_label, self.localize_plot_light_radio, self.localize_plot_dark_radio):
            widget.setFont(font)
            row.addWidget(widget)
        row.addStretch()
        self.localize_plot_light_radio.setToolTip('Sky maps with a white background')
        self.localize_plot_dark_radio.setToolTip('Sky maps with a black background')
        (self.localize_plot_light_radio if localize_backend.DEFAULT_PLOT_STYLE == 'light'
         else self.localize_plot_dark_radio).setChecked(True)

        ui.localize_grb_button.setGeometry(QtCore.QRect(20, 164, 200, 38))
        self.localize_show_plots_button = QtWidgets.QPushButton('Show Location Plots', ui.localize_group)
        self.localize_show_plots_button.setFont(font)
        self.localize_show_plots_button.setGeometry(QtCore.QRect(240, 164, 200, 38))
        self.localize_show_plots_button.setToolTip('Show the all-sky and zoom-in sky maps of the last Localize GRB! run')
        self.localize_show_plots_button.setEnabled(False)  # enabled after a successful localization
        self.localize_show_plots_button.clicked.connect(self.localize_show_plots)

        for widget in (self.localize_plot_style_widget, self.localize_show_plots_button):
            widget.show()

        self.localize_thread = None
        self.localize_result_window = None
        self.localize_plot_windows = {}   # plot style -> PlotViewerWindow (one window per style)
        # last successful run: its input (run key) and result, to re-show it / draw another style
        self.localize_last_run_key = None
        self.localize_last_result = None

    ### localizer_setup_end ###

    ### localizer_link_interface ###

    def find_input_file(self):

        # Get input file
        self.find_input_data, _ = QFileDialog.getOpenFileName(self, "Open file", "./")

        # Cache input file
        if len(self.find_input_data) != 0: # with input file
            self.find_cached_input_file = self.find_input_data

            # Print cached input file
            self.ui.find_input_file_text.setText(self.find_cached_input_file)

            # Turn on relevant function and update it
            self.ui.find_slice_time_group.setEnabled(True)
            self.ui.find_slice_energy_group.setEnabled(True)
            self.ui.find_preview_lc_button.setEnabled(True)
            self.ui.find_search_grb_button.setEnabled(True)
            self.find_slice()

        if self.ui.find_preview_lc_button.isEnabled() or self.ui.find_search_grb_button.isEnabled():
            self.find_main_band_check_box.setEnabled(True)
            self.find_main_band_toggled(self.find_main_band_check_box.isChecked())
            # plots of the previous file no longer match the selected file
            self.find_last_plot_paths = {}
            self.find_show_plots_button.setEnabled(False)

    def find_plot_style(self):
        return 'dark' if self.find_plot_dark_radio.isChecked() else 'light'

    def find_show_plots(self):
        paths = [(title, self.find_last_plot_paths.get(key)) for key, title in
                 (('bkgfit', 'Background Fit'), ('accumulative', 'Cumulative Light Curve'))]
        paths = [(title, path) for title, path in paths if path and os.path.exists(path)]
        if not paths:
            QtWidgets.QMessageBox.warning(self, 'Show Output Plots', 'The output plots were not found.')
            return
        self.find_plot_window = PlotViewerWindow(paths, self)
        self.find_plot_window.show()

    def find_main_band_toggled(self, checked):
        # Default band -> Slice Energy is not used; otherwise Slice Energy defines the band
        self.ui.find_slice_energy_group.setChecked(not checked)
        self.ui.find_slice_energy_group.setEnabled(not checked)
        self.find_slice()

    def find_slice(self):

        if self.ui.find_slice_time_group.isChecked():
            self.find_slice_time_flag = True
            self.find_slice_time_start = self.ui.find_slice_time_start_line.text()
            self.find_slice_time_end = self.ui.find_slice_time_end_line.text()
        else:
            self.find_slice_time_flag = False
        
        if self.ui.find_slice_energy_group.isChecked():
            self.find_slice_energy_flag = True
            self.find_slice_energy_min = self.ui.find_slice_energy_min_line.text()
            self.find_slice_energy_max = self.ui.find_slice_energy_max_line.text()
        else:
            self.find_slice_energy_flag = False

        if ((self.find_slice_time_flag == False) and (self.find_slice_energy_flag == False)) or \
            ((self.find_slice_time_flag == False) and (self.find_slice_energy_flag == True) and (len(self.find_slice_energy_min) != 0) and (len(self.find_slice_energy_max) != 0)) or \
            ((self.find_slice_time_flag == True) and (len(self.find_slice_time_start) != 0) and (len(self.find_slice_time_end) != 0) and (self.find_slice_energy_flag == False)) or \
            ((self.find_slice_time_flag == True) and (len(self.find_slice_time_start) != 0) and (len(self.find_slice_time_end) != 0) and (self.find_slice_energy_flag == True) and (len(self.find_slice_energy_min) != 0) and (len(self.find_slice_energy_max) != 0)):
            self.ui.find_preview_lc_button.setEnabled(True)
            self.ui.find_search_grb_button.setEnabled(True)
        else:
            self.ui.find_preview_lc_button.setEnabled(False)
            self.ui.find_search_grb_button.setEnabled(False)
            
    def find_get_threshold_p_value(self):
        
        # Get threshold p-value from UI
        threshold_p_value_text = self.ui.Threshold_P_Value_line.text()
        
        try:
            threshold_p_value = float(threshold_p_value_text)
        except ValueError:
            threshold_p_value = 0.001
            self.ui.Threshold_P_Value_line.setText(str(threshold_p_value))
            print('Invalid threshold p-value. Use default value 0.001.')
            
        if not (0 < threshold_p_value < 1):
            threshold_p_value = 0.001
            self.ui.Threshold_P_Value_line.setText(str(threshold_p_value))
            print('Threshold p-value should be between 0 and 1. Use default value 0.001.')
            
        return threshold_p_value
            
    def localize_input_file(self):

        # Get input file (the Find Trigger output); start in the folder of the current one
        start_dir = os.path.dirname(getattr(self, 'localize_cached_input_file', '') or '') or './'
        self.localize_input_data, _ = QFileDialog.getOpenFileName(
            self, "Open file", start_dir,
            "Find Trigger output (*_trigger_output.csv);;CSV files (*.csv);;All files (*)")

        # Cache input file
        if len(self.localize_input_data) != 0: # with input file
            self.localize_set_input_file(self.localize_input_data)

    def localize_set_input_file(self, path):
        self.localize_cached_input_file = path

        # Print cached input file
        self.ui.localize_input_file_text.setText(self.localize_cached_input_file)

        # Turn on relevant function; plots of the previous file no longer match
        self.ui.localize_grb_button.setEnabled(True)
        # Show Location Plots only for the result of this (unchanged) file
        self.localize_show_plots_button.setEnabled(
            self.localize_last_result is not None and self.localize_last_run_key == (path, _mtime(path)))

    def localize_plot_style(self):
        return 'dark' if self.localize_plot_dark_radio.isChecked() else 'light'

    def localize_show_plots(self):
        """Show the sky maps of the last localization in the selected plot style. A style not
        drawn yet is drawn now from the kept fit (no refitting); each style has its own window."""
        result = self.localize_last_result
        if result is None:
            return
        style = self.localize_plot_style()

        def titled_paths():
            paths = []
            for unit_result in result.get('unit_results', []):
                unit = unit_result['unit'].capitalize()
                plot_paths = unit_result.get('plot_paths', {}).get(style, {})
                paths += [(f'{unit}: All-Sky Map', plot_paths.get('all_sky')),
                          (f'{unit}: Zoom-in Sky Map', plot_paths.get('zoom'))]
            return paths

        paths = titled_paths()
        if not paths or not all(path and os.path.exists(path) for _, path in paths):
            QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
            self.localize_show_plots_button.setEnabled(False)
            try:
                localize_backend.draw_sky_maps(result, style)
            except Exception as error:
                QtWidgets.QMessageBox.critical(self, 'Show Location Plots',
                                               f'Drawing the {style} sky maps failed:\n{type(error).__name__}: {error}')
                return
            finally:
                QtWidgets.QApplication.restoreOverrideCursor()
                self.localize_show_plots_button.setEnabled(True)
            self.localize_plot_windows.pop(style, None)  # files were redrawn: rebuild the window
            paths = titled_paths()

        paths = [(title, path) for title, path in paths if path and os.path.exists(path)]
        if not paths:
            QtWidgets.QMessageBox.warning(self, 'Show Location Plots', 'The sky maps were not found.')
            return
        window = self.localize_plot_windows.get(style)
        if window is None:
            window = PlotViewerWindow(paths, self,
                                      window_title=f'Report Location - Sky Maps ({style.capitalize()})')
            self.localize_plot_windows[style] = window
        _raise_window(window)
            
    ### localizer_link_interface_end ###

    ### localizer_run ###

    def find_preview(self):

        if self.ui.find_slice_time_group.isChecked():
            self.find_df_temp = csv2df(self.find_cached_input_file)
            self.find_df = slice_GTI(self.find_df_temp, int(self.find_slice_time_start), int(self.find_slice_time_end))
        else:
            self.find_df = csv2df(self.find_cached_input_file)
        
        self.find_open_preview_window()

        self.find_df_grouped = self.find_df.groupby(['GTM ID'])

        self.find_plot_preview(self.find_df_grouped.get_group((0)), self.find_df_grouped.get_group((1)))

    def find_open_preview_window(self):

        # Create layout to hold multiple subplot
        self.find_preview_pg_layout = pg.GraphicsLayoutWidget(title='Preview')
        self.find_preview_pg_layout.showMaximized()
        self.find_preview_pg_layout.setBackground('w')
    
    def find_plot_preview(self, df_master, df_slave):
            
        # Add subplot
        self.find_preview_pg_layout_master \
        = self.find_preview_pg_layout.addPlot(row=0,
                                            col=0, 
                                            title='Master Light Curve (bin = 1s)', 
                                            labels={'left': 'Count [#/bin]', 'bottom': 'Time [s]'})
        self.find_preview_pg_layout_slave \
        = self.find_preview_pg_layout.addPlot(row=0, 
                                            col=1, 
                                            title='Slave Light Curve (bin = 1s)', 
                                            labels={'left': 'Count [#/bin]', 'bottom': 'Time [s]'})

        # Bin data
        self.find_df_master_hist, self.find_df_master_bin_edges = \
        np.histogram(
            df_master['Relative Time'], 
            bins=np.arange(
                int(np.min(df_master['Relative Time'])), 
                int(np.max(df_master['Relative Time']))+1, 
                1), 
            density=False)
        self.find_df_slave_hist, self.find_df_slave_bin_edges = \
        np.histogram(
            df_slave['Relative Time'], 
            bins=np.arange(
                int(np.min(df_slave['Relative Time'])), 
                int(np.max(df_slave['Relative Time']))+1, 
                1), 
            density=False)

        # Plot
        self.find_preview_pg_layout_master_line \
        = self.find_preview_pg_layout_master.plot(self.find_df_master_bin_edges[:-1], 
                                                self.find_df_master_hist, 
                                                pen=pg.mkPen(color=(255, 0, 0), width=3))
        self.find_preview_pg_layout_slave_line \
        = self.find_preview_pg_layout_slave.plot(self.find_df_slave_bin_edges[:-1], 
                                                self.find_df_slave_hist, 
                                                pen=pg.mkPen(color=(0, 0, 255), width=3))
    
    def find_search(self):
        if self.find_trigger_thread is not None and self.find_trigger_thread.isRunning():
            _raise_window(self.find_result_window)
            return

        try:
            p_value = self.find_get_threshold_p_value()
            main_band = self._find_main_energy_band()
            time_slice = self._find_time_slice()
        except ValueError as error:
            QtWidgets.QMessageBox.warning(self, 'Find Trigger', str(error))
            return

        # Same input file (unchanged) and settings as the last finished run: show that result again
        run_key = (self.find_cached_input_file, _mtime(self.find_cached_input_file),
                   p_value, main_band, time_slice, self.find_plot_style())
        last = self.find_last_result
        if (run_key == self.find_last_run_key and last is not None and self.find_result_window is not None
                and _mtime(last.get('trigger_output_path')) == last.get('_trigger_output_mtime')):
            self.find_last_plot_paths = last.get('plot_paths', {})
            self.find_show_plots_button.setEnabled(bool(self.find_last_plot_paths))
            self.find_result_window.append_log(
                '\n(Search GRB! again with the same input and settings: showing the last result, not recomputed.)')
            _raise_window(self.find_result_window)
            return
        self.find_last_run_key = None
        self.find_last_result = None

        self.find_result_window = TriggerResultWindow(self)
        self.find_result_window.show()

        self.find_trigger_thread = TriggerThread(
            self.find_cached_input_file,
            find_backend.output_dir_for(self.find_cached_input_file, OUTPUT_DIR),
            p_value, main_band, time_slice, plot_style=self.find_plot_style())
        thread = self.find_trigger_thread
        window = self.find_result_window
        thread.log_signal.connect(window.append_log)
        thread.progress_signal.connect(window.set_progress)
        thread.finished_signal.connect(self.find_search_finished)
        thread.failed_signal.connect(self.find_search_failed)
        window.cancel_button.clicked.connect(thread.cancel)

        self._find_pending_run_key = run_key
        self._find_set_running(True)
        thread.start()

    def find_search_finished(self, result):
        self._find_set_running(False)
        self.find_result_window.show_result(result)
        self.find_last_plot_paths = result.get('plot_paths', {})
        self.find_show_plots_button.setEnabled(bool(self.find_last_plot_paths))
        result['_trigger_output_mtime'] = _mtime(result.get('trigger_output_path'))
        self.find_last_run_key = self._find_pending_run_key
        self.find_last_result = result
        # The new trigger output becomes the input of Report Location (can still be changed)
        if result.get('trigger_output_path'):
            self.localize_set_input_file(result['trigger_output_path'])
        print('==============================')
        print('Can start to localize GRB!')

    def find_search_failed(self, message):
        self._find_set_running(False)
        self.find_result_window.show_failure(message)
        QtWidgets.QMessageBox.critical(self.find_result_window, 'Find Trigger failed', message)

    def localize_start(self):
        if self.localize_thread is not None and self.localize_thread.isRunning():
            _raise_window(self.localize_result_window)
            return

        # Same trigger output (unchanged) as the last finished run: show that result again.
        # The plot style does not matter here: Show Location Plots draws a missing style.
        run_key = (self.localize_cached_input_file, _mtime(self.localize_cached_input_file))
        if (run_key == self.localize_last_run_key and self.localize_last_result is not None
                and self.localize_result_window is not None
                and all(os.path.exists(u['fitted_info_path']) for u in self.localize_last_result['unit_results'])):
            self.localize_show_plots_button.setEnabled(True)
            self.localize_result_window.append_log(
                '\n(Localize GRB! again with the same trigger output: showing the last result, not recomputed. '
                'Use Show Location Plots for the sky maps in the selected style.)')
            _raise_window(self.localize_result_window)
            return
        self.localize_last_run_key = None
        self.localize_last_result = None
        for window in self.localize_plot_windows.values():
            window.close()
        self.localize_plot_windows = {}

        self.localize_result_window = LocalizeResultWindow(self)
        self.localize_result_window.show()

        self.localize_thread = LocalizeThread(self.localize_cached_input_file, plot_style=self.localize_plot_style())
        thread = self.localize_thread
        window = self.localize_result_window
        thread.log_signal.connect(window.append_log)
        thread.progress_signal.connect(window.set_progress)
        thread.finished_signal.connect(self.localize_finished)
        thread.failed_signal.connect(self.localize_failed)
        window.cancel_button.clicked.connect(thread.cancel)

        self._localize_pending_run_key = run_key
        self._localize_set_running(True)
        thread.start()

    def localize_finished(self, result):
        self._localize_set_running(False)
        self.localize_result_window.show_result(result)
        self.localize_last_run_key = self._localize_pending_run_key
        self.localize_last_result = result
        self.localize_show_plots_button.setEnabled(bool(result.get('unit_results')))

    def localize_failed(self, message):
        self._localize_set_running(False)
        self.localize_result_window.show_failure(message)
        QtWidgets.QMessageBox.critical(self.localize_result_window, 'Report Location failed', message)

    ### localizer_run_end ###

    ### localizer_helpers ###

    def _find_set_running(self, running):
        if running:
            self.find_show_plots_button.setEnabled(False)
        self.ui.find_search_grb_button.setEnabled(not running)
        self.ui.find_input_file_button.setEnabled(not running)
        self.ui.localize_grb_button.setEnabled(
            (not running) and bool(getattr(self, 'localize_cached_input_file', '')))
        if not running:
            self.find_slice()  # restore the normal button state

    def _find_main_energy_band(self):
        if self.find_main_band_check_box.isChecked():
            return find_backend.DEFAULT_MAIN_ENERGY_BAND
        try:
            lo = float(self.ui.find_slice_energy_min_line.text())
            hi = float(self.ui.find_slice_energy_max_line.text())
        except ValueError:
            raise ValueError('Slice Energy Min/Max must be numbers (keV).')
        if not (0 <= lo < hi):
            raise ValueError('Slice Energy must satisfy 0 <= Min < Max.')
        return (lo, hi)

    def _find_time_slice(self):
        if not self.ui.find_slice_time_group.isChecked():
            return None
        try:
            t0 = float(self.ui.find_slice_time_start_line.text())
            t1 = float(self.ui.find_slice_time_end_line.text())
        except ValueError:
            raise ValueError('Slice Time Start/End must be numbers (s).')
        if not t0 < t1:
            raise ValueError('Slice Time must satisfy Start < End.')
        return (t0, t1)

    def _localize_set_running(self, running):
        # Find Trigger and Report Location both draw with matplotlib: never run them at the same time
        if running:
            self.localize_show_plots_button.setEnabled(False)
        self.ui.localize_grb_button.setEnabled(not running)
        self.ui.localize_input_file_button.setEnabled(not running)
        self.ui.find_input_file_button.setEnabled(not running)
        if running:
            self.ui.find_search_grb_button.setEnabled(False)
        elif getattr(self, 'find_cached_input_file', ''):
            self.find_slice()  # restore the normal button state

    ### localizer_helpers_end ###


def _mtime(path):
    """Modification time of path, or None if it does not exist."""
    try:
        return os.path.getmtime(path)
    except (OSError, TypeError):
        return None


def _raise_window(window):
    """Show a (possibly closed or minimized) window again and bring it to the front."""
    if window is None:
        return
    window.setWindowState(window.windowState() & ~QtCore.Qt.WindowMinimized)
    window.show()
    window.raise_()
    window.activateWindow()


def _ui_font():
    """Same font as the other Localizer widgets (Arial, 18 px)."""
    font = QtGui.QFont()
    font.setFamily('Arial')
    font.setPixelSize(18)
    return font


class ScaledImageLabel(QtWidgets.QLabel):
    """Shows an image scaled to the label size, keeping the aspect ratio."""

    def __init__(self, path, parent=None):
        super().__init__(parent)
        self._pixmap = QtGui.QPixmap(path)
        self.setAlignment(QtCore.Qt.AlignCenter)
        self.setMinimumSize(200, 150)
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Ignored)

    def resizeEvent(self, event):
        if not self._pixmap.isNull():
            self.setPixmap(self._pixmap.scaled(self.size(), QtCore.Qt.KeepAspectRatio,
                                               QtCore.Qt.SmoothTransformation))
        super().resizeEvent(event)


class PlotViewerWindow(QtWidgets.QWidget):
    """Separate window with one tab per output plot."""

    def __init__(self, titled_paths, parent=None, window_title='Find Trigger - Output Plots'):
        super().__init__(parent, QtCore.Qt.Window)
        self.setWindowTitle(window_title)
        self.resize(1100, 600)
        layout = QtWidgets.QVBoxLayout(self)
        tabs = QtWidgets.QTabWidget()
        for title, path in titled_paths:
            page = QtWidgets.QWidget()
            page_layout = QtWidgets.QVBoxLayout(page)
            page_layout.addWidget(ScaledImageLabel(path), stretch=1)
            name = QtWidgets.QLabel(os.path.basename(path))
            name.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            page_layout.addWidget(name)
            tabs.addTab(page, title)
        layout.addWidget(tabs)


class TriggerResultWindow(QtWidgets.QWidget):
    """Separate window: progress bar, log, and the result summary."""

    SUMMARY_ROWS = [
        ('Trigger', None),
        ('Trigger UTC', 'trigger_utc'),
        ('Trigger time [s]', 'trigger_time'),
        ('Trigger end time [s]', 'trigger_end_time'),
        ('Smallest triggering bin [s]', 'min_trigger_time_bin'),
        ('Selected unit', 'selected_unit'),
        ('T05 / T25 / T75 / T95 [s]', None),
        ('T50 [s]', 'T50'),
        ('T90 [s]', 'T90'),
        ('Main energy band [keV]', None),
        ('Threshold p-value', 'p_value'),
        ('Plot style', 'plot_style'),
        ('Output folder', 'out_dir'),
    ]

    def __init__(self, parent=None):
        super().__init__(parent, QtCore.Qt.Window)
        self.setWindowTitle('Find Trigger - Result')
        self.resize(720, 640)
        self.out_dir = None

        layout = QtWidgets.QVBoxLayout(self)

        self.status_label = QtWidgets.QLabel('Running...')
        layout.addWidget(self.status_label)

        self.progress_bar = QtWidgets.QProgressBar()
        self.progress_bar.setRange(0, 6)
        self.progress_bar.setValue(0)
        layout.addWidget(self.progress_bar)

        self.log_text = QtWidgets.QPlainTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont))
        layout.addWidget(self.log_text, stretch=3)

        self.summary_table = QtWidgets.QTableWidget(0, 2)
        self.summary_table.setHorizontalHeaderLabels(['Item', 'Value'])
        self.summary_table.horizontalHeader().setStretchLastSection(True)
        self.summary_table.verticalHeader().setVisible(False)
        self.summary_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        layout.addWidget(self.summary_table, stretch=2)

        buttons = QtWidgets.QHBoxLayout()
        self.cancel_button = QtWidgets.QPushButton('Cancel')
        self.open_folder_button = QtWidgets.QPushButton('Open Output Folder')
        self.open_folder_button.setEnabled(False)
        self.open_folder_button.clicked.connect(self.open_output_folder)
        self.close_button = QtWidgets.QPushButton('Close')
        self.close_button.clicked.connect(self.close)
        buttons.addWidget(self.cancel_button)
        buttons.addStretch()
        buttons.addWidget(self.open_folder_button)
        buttons.addWidget(self.close_button)
        layout.addLayout(buttons)

    def append_log(self, text):
        self.log_text.appendPlainText(text)

    def set_progress(self, step, total, text):
        self.progress_bar.setRange(0, total)
        self.progress_bar.setValue(step)
        self.status_label.setText(text)

    def show_result(self, result):
        self.cancel_button.setEnabled(False)
        self.progress_bar.setValue(self.progress_bar.maximum())
        self.status_label.setText('Done: trigger found.')
        self.out_dir = result.get('out_dir')
        self.open_folder_button.setEnabled(bool(self.out_dir))

        rows = []
        for label, key in self.SUMMARY_ROWS:
            if label == 'Trigger':
                value = 'Yes'
            elif label.startswith('T05'):
                value = ' / '.join(f"{result[k]:.3f}" for k in ('T05', 'T25', 'T75', 'T95'))
            elif label.startswith('Main energy band'):
                value = '{:g}-{:g}'.format(*result['main_energy_band'])
            else:
                value = result.get(key, '')
                if isinstance(value, float):
                    value = f'{value:.4f}' if key not in ('p_value',) else f'{value:g}'
            rows.append((label, str(value)))
        for name, src, bkg, sig in result.get('band_summary', []):
            rows.append((f'SRC / BKG / SRC/sqrt(BKG), {name} keV', f'{src:.2f} / {bkg:.2f} / {sig:.2f}'))
        rows.append(('Trigger output CSV', result.get('trigger_output_path', '')))

        self.summary_table.setRowCount(len(rows))
        for i, (label, value) in enumerate(rows):
            self.summary_table.setItem(i, 0, QtWidgets.QTableWidgetItem(label))
            self.summary_table.setItem(i, 1, QtWidgets.QTableWidgetItem(value))
        self.summary_table.resizeColumnToContents(0)

    def show_failure(self, message):
        self.cancel_button.setEnabled(False)
        self.status_label.setText(f'Failed: {message}')
        self.append_log(f'FAILED: {message}')

    def open_output_folder(self):
        if self.out_dir:
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(self.out_dir))


class LocalizeResultWindow(TriggerResultWindow):
    """Same window as Find Trigger (progress bar, log, summary) for Report Location."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Report Location - Result')

    def show_result(self, result):
        self.cancel_button.setEnabled(False)
        self.progress_bar.setValue(self.progress_bar.maximum())
        self.status_label.setText('Done: GRB localized.')
        self.out_dir = result.get('out_dir')
        self.open_folder_button.setEnabled(bool(self.out_dir))

        rows = [
            ('Trigger output CSV', result.get('trigger_output_path', '')),
            ('Trigger UTC', result.get('trigger_utc', '')),
            ('T50 / T90 [s]', f"{result.get('T50')} / {result.get('T90')}"),
            ('SRC Master / Slave (50-300 keV)',
             f"{result['src_count_sum_master']:.2f} / {result['src_count_sum_slave']:.2f}"),
            ('Delta / 1-sigma', f"{result['delta_unit_counts']:.2f} / {result['unit_counts_sigma']:.2f}"),
            ('Localized with', ' and '.join(result.get('units', []))),
        ]
        for u in result.get('unit_results', []):
            name = u['unit'].capitalize()
            rows += [
                (f'{name}: RA / Dec [deg]', f"{u['fit_ra']:.3f} / {u['fit_dec']:.3f}"),
                (f'{name}: spectrum (table)', f"{u['fit_spectrum_type']} ({u['fit_table']})"),
                (f'{name}: N', f"{u['fit_N']:.4g}"),
                (f'{name}: theta / phi (TASA) [deg]', f"{u['fit_theta']:.3f} / {u['fit_phi']:.3f}"),
                (f'{name}: chi2 min', f"{u['chi2_min']:.3f}"),
                (f'{name}: points inside 3 sigma', str(u['n_points_3sigma'])),
            ]
        rows += [
            ('Sun placed at', result.get('sun_time', '')),
            ('Output folder', result.get('out_dir', '')),
        ]

        self.summary_table.setRowCount(len(rows))
        for i, (label, value) in enumerate(rows):
            self.summary_table.setItem(i, 0, QtWidgets.QTableWidgetItem(label))
            self.summary_table.setItem(i, 1, QtWidgets.QTableWidgetItem(str(value)))
        self.summary_table.resizeColumnToContents(0)
