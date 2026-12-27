#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#
# SPDX-License-Identifier: GPL-3.0
#
# GNU Radio Python Flow Graph
# Title: openwifi IQ -> USRP (TX)
# Author: openwifi_work
# Description: openwifi IQ -> USRP (TX)
# GNU Radio version: 3.10.9.2

from PyQt5 import Qt
from gnuradio import qtgui
from gnuradio import gr
from gnuradio.filter import firdes
from gnuradio.fft import window
import sys
import signal
from PyQt5 import Qt
from argparse import ArgumentParser
from gnuradio.eng_arg import eng_float, intx
from gnuradio import eng_notation
from gnuradio import uhd
import time
import ow_tx_burst_timer as burst_timer  # embedded python block
import ow_tx_ow_source as ow_source  # embedded python block
import sip



class ow_tx(gr.top_block, Qt.QWidget):

    def __init__(self):
        gr.top_block.__init__(self, "openwifi IQ -> USRP (TX)", catch_exceptions=True)
        Qt.QWidget.__init__(self)
        self.setWindowTitle("openwifi IQ -> USRP (TX)")
        qtgui.util.check_set_qss()
        try:
            self.setWindowIcon(Qt.QIcon.fromTheme('gnuradio-grc'))
        except BaseException as exc:
            print(f"Qt GUI: Could not set Icon: {str(exc)}", file=sys.stderr)
        self.top_scroll_layout = Qt.QVBoxLayout()
        self.setLayout(self.top_scroll_layout)
        self.top_scroll = Qt.QScrollArea()
        self.top_scroll.setFrameStyle(Qt.QFrame.NoFrame)
        self.top_scroll_layout.addWidget(self.top_scroll)
        self.top_scroll.setWidgetResizable(True)
        self.top_widget = Qt.QWidget()
        self.top_scroll.setWidget(self.top_widget)
        self.top_layout = Qt.QVBoxLayout(self.top_widget)
        self.top_grid_layout = Qt.QGridLayout()
        self.top_layout.addLayout(self.top_grid_layout)

        self.settings = Qt.QSettings("GNU Radio", "ow_tx")

        try:
            geometry = self.settings.value("geometry")
            if geometry:
                self.restoreGeometry(geometry)
        except BaseException as exc:
            print(f"Qt GUI: Could not restore geometry: {str(exc)}", file=sys.stderr)

        ##################################################
        # Variables
        ##################################################
        self.fc_mhz = fc_mhz = 2412
        self.tx_scale = tx_scale = 1.0
        self.tx_gain = tx_gain = 0.7
        self.samp_rate = samp_rate = 20e6
        self.lo_offset = lo_offset = 0
        self.interval_ms = interval_ms = 2.0
        self.freq = freq = fc_mhz * 1e6
        self.files = files = '/home/ahmed/openwifi_work/results/image_mcs7_sgi_snr30/tx/iq/tx_*.txt'

        ##################################################
        # Blocks
        ##################################################

        self.usrp_sink = uhd.usrp_sink(
            ",".join(('addr=192.168.10.101', "")),
            uhd.stream_args(
                cpu_format="fc32",
                args='',
                channels=list(range(0,1)),
            ),
            'packet_len',
        )
        self.usrp_sink.set_samp_rate(samp_rate)
        self.usrp_sink.set_time_now(uhd.time_spec(time.time()), uhd.ALL_MBOARDS)

        self.usrp_sink.set_center_freq(uhd.tune_request(freq, rf_freq=freq - lo_offset, rf_freq_policy=uhd.tune_request.POLICY_MANUAL), 0)
        self.usrp_sink.set_antenna("TX/RX", 0)
        self.usrp_sink.set_normalized_gain(tx_gain, 0)
        self.tx_view = qtgui.time_sink_c(
            20000, #size
            samp_rate, #samp_rate
            "TX samples (1 ms)", #name
            1, #number of inputs
            None # parent
        )
        self.tx_view.set_update_time(0.10)
        self.tx_view.set_y_axis(-1, 1)

        self.tx_view.set_y_label('Amplitude', "")

        self.tx_view.enable_tags(True)
        self.tx_view.set_trigger_mode(qtgui.TRIG_MODE_FREE, qtgui.TRIG_SLOPE_POS, 0.0, 0, 0, "")
        self.tx_view.enable_autoscale(False)
        self.tx_view.enable_grid(False)
        self.tx_view.enable_axis_labels(True)
        self.tx_view.enable_control_panel(False)
        self.tx_view.enable_stem_plot(False)


        labels = ['Signal 1', 'Signal 2', 'Signal 3', 'Signal 4', 'Signal 5',
            'Signal 6', 'Signal 7', 'Signal 8', 'Signal 9', 'Signal 10']
        widths = [1, 1, 1, 1, 1,
            1, 1, 1, 1, 1]
        colors = ['blue', 'red', 'green', 'black', 'cyan',
            'magenta', 'yellow', 'dark red', 'dark green', 'dark blue']
        alphas = [1.0, 1.0, 1.0, 1.0, 1.0,
            1.0, 1.0, 1.0, 1.0, 1.0]
        styles = [1, 1, 1, 1, 1,
            1, 1, 1, 1, 1]
        markers = [-1, -1, -1, -1, -1,
            -1, -1, -1, -1, -1]


        for i in range(2):
            if len(labels[i]) == 0:
                if (i % 2 == 0):
                    self.tx_view.set_line_label(i, "Re{{Data {0}}}".format(i/2))
                else:
                    self.tx_view.set_line_label(i, "Im{{Data {0}}}".format(i/2))
            else:
                self.tx_view.set_line_label(i, labels[i])
            self.tx_view.set_line_width(i, widths[i])
            self.tx_view.set_line_color(i, colors[i])
            self.tx_view.set_line_style(i, styles[i])
            self.tx_view.set_line_marker(i, markers[i])
            self.tx_view.set_line_alpha(i, alphas[i])

        self._tx_view_win = sip.wrapinstance(self.tx_view.qwidget(), Qt.QWidget)
        self.top_layout.addWidget(self._tx_view_win)
        self.ow_source = ow_source.blk(files=files, fmt='auto', tx_scale=tx_scale, txt_bb_gain=250, pad_front=100, pad_tail=1000, repeat=1, max_packets=0, fill_gaps=False, interval_ms=interval_ms, lead_samples=0, samp_rate=samp_rate, stop_when_done=False)
        self.burst_timer = burst_timer.blk(delay=0.1, interval_ms=interval_ms, samp_rate=samp_rate)


        ##################################################
        # Connections
        ##################################################
        self.connect((self.burst_timer, 0), (self.tx_view, 0))
        self.connect((self.burst_timer, 0), (self.usrp_sink, 0))
        self.connect((self.ow_source, 0), (self.burst_timer, 0))


    def closeEvent(self, event):
        self.settings = Qt.QSettings("GNU Radio", "ow_tx")
        self.settings.setValue("geometry", self.saveGeometry())
        self.stop()
        self.wait()

        event.accept()

    def get_fc_mhz(self):
        return self.fc_mhz

    def set_fc_mhz(self, fc_mhz):
        self.fc_mhz = fc_mhz
        self.set_freq(self.fc_mhz * 1e6)

    def get_tx_scale(self):
        return self.tx_scale

    def set_tx_scale(self, tx_scale):
        self.tx_scale = tx_scale
        self.ow_source.tx_scale = self.tx_scale

    def get_tx_gain(self):
        return self.tx_gain

    def set_tx_gain(self, tx_gain):
        self.tx_gain = tx_gain
        self.usrp_sink.set_normalized_gain(self.tx_gain, 0)

    def get_samp_rate(self):
        return self.samp_rate

    def set_samp_rate(self, samp_rate):
        self.samp_rate = samp_rate
        self.ow_source.samp_rate = self.samp_rate
        self.burst_timer.samp_rate = self.samp_rate
        self.usrp_sink.set_samp_rate(self.samp_rate)
        self.tx_view.set_samp_rate(self.samp_rate)

    def get_lo_offset(self):
        return self.lo_offset

    def set_lo_offset(self, lo_offset):
        self.lo_offset = lo_offset
        self.usrp_sink.set_center_freq(uhd.tune_request(self.freq, rf_freq=self.freq - self.lo_offset, rf_freq_policy=uhd.tune_request.POLICY_MANUAL), 0)

    def get_interval_ms(self):
        return self.interval_ms

    def set_interval_ms(self, interval_ms):
        self.interval_ms = interval_ms
        self.ow_source.interval_ms = self.interval_ms

    def get_freq(self):
        return self.freq

    def set_freq(self, freq):
        self.freq = freq
        self.usrp_sink.set_center_freq(uhd.tune_request(self.freq, rf_freq=self.freq - self.lo_offset, rf_freq_policy=uhd.tune_request.POLICY_MANUAL), 0)

    def get_files(self):
        return self.files

    def set_files(self, files):
        self.files = files
        self.ow_source.files = self.files




def main(top_block_cls=ow_tx, options=None):

    qapp = Qt.QApplication(sys.argv)

    tb = top_block_cls()

    tb.start()

    tb.show()

    def sig_handler(sig=None, frame=None):
        tb.stop()
        tb.wait()

        Qt.QApplication.quit()

    signal.signal(signal.SIGINT, sig_handler)
    signal.signal(signal.SIGTERM, sig_handler)

    timer = Qt.QTimer()
    timer.start(500)
    timer.timeout.connect(lambda: None)

    qapp.exec_()

if __name__ == '__main__':
    main()
