#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#
# SPDX-License-Identifier: GPL-3.0
#
# GNU Radio Python Flow Graph
# Title: openwifi IQ through a simulated channel (no USRP)
# Author: openwifi_work
# Description: openwifi IQ through a simulated channel (no USRP)
# GNU Radio version: 3.10.9.2

from gnuradio import channels
from gnuradio.filter import firdes
from gnuradio import gr
from gnuradio.fft import window
import sys
import signal
from argparse import ArgumentParser
from gnuradio.eng_arg import eng_float, intx
from gnuradio import eng_notation
import ow_loop_sim_ow_sink as ow_sink  # embedded python block
import ow_loop_sim_ow_source as ow_source  # embedded python block




class ow_loop_sim(gr.top_block):

    def __init__(self, snr_db=25, cfo_hz=3000, files='/home/ahmed/openwifi_work/results/image_mcs7_sgi_snr30/tx/iq/tx_*.txt', outdir='/home/ahmed/openwifi_work/results/gnuradio_sim', max_packets=0):
        gr.top_block.__init__(self, "openwifi IQ through a simulated channel (no USRP)", catch_exceptions=True)

        ##################################################
        # Parameters
        ##################################################
        self.snr_db = snr_db
        self.cfo_hz = cfo_hz
        self.files = files
        self.outdir = outdir
        self.max_packets = max_packets

        ##################################################
        # Variables
        ##################################################
        self.fc_mhz = fc_mhz = 2412
        self.tx_scale = tx_scale = 1.0
        self.samp_rate = samp_rate = 20e6
        self.freq = freq = fc_mhz * 1e6

        ##################################################
        # Blocks
        ##################################################

        self.ow_source = ow_source.blk(files=files, fmt='auto', tx_scale=tx_scale, txt_bb_gain=250, pad_front=100, pad_tail=1000, repeat=1, max_packets=max_packets, fill_gaps=True, interval_ms=2.0, lead_samples=20000, samp_rate=samp_rate, stop_when_done=True)
        self.ow_sink = ow_sink.blk(outdir=outdir, fc_mhz=fc_mhz, thresh_db=10.0, pre=100, post=600, min_len=400, max_len=30000, rms_target=7500.0, samp_rate=samp_rate)
        self.channel = channels.channel_model(
            noise_voltage=(tx_scale * 7478 / 32768 * 10 ** (-snr_db / 20)),
            frequency_offset=(cfo_hz / samp_rate),
            epsilon=(1 + cfo_hz / (fc_mhz * 1e6)),
            taps=[1.0 + 0j],
            noise_seed=1,
            block_tags=False)


        ##################################################
        # Connections
        ##################################################
        self.connect((self.channel, 0), (self.ow_sink, 0))
        self.connect((self.ow_source, 0), (self.channel, 0))


    def get_snr_db(self):
        return self.snr_db

    def set_snr_db(self, snr_db):
        self.snr_db = snr_db
        self.channel.set_noise_voltage((self.tx_scale * 7478 / 32768 * 10 ** (-self.snr_db / 20)))

    def get_cfo_hz(self):
        return self.cfo_hz

    def set_cfo_hz(self, cfo_hz):
        self.cfo_hz = cfo_hz
        self.channel.set_frequency_offset((self.cfo_hz / self.samp_rate))
        self.channel.set_timing_offset((1 + self.cfo_hz / (self.fc_mhz * 1e6)))

    def get_files(self):
        return self.files

    def set_files(self, files):
        self.files = files
        self.ow_source.files = self.files

    def get_outdir(self):
        return self.outdir

    def set_outdir(self, outdir):
        self.outdir = outdir
        self.ow_sink.outdir = self.outdir

    def get_max_packets(self):
        return self.max_packets

    def set_max_packets(self, max_packets):
        self.max_packets = max_packets
        self.ow_source.max_packets = self.max_packets

    def get_fc_mhz(self):
        return self.fc_mhz

    def set_fc_mhz(self, fc_mhz):
        self.fc_mhz = fc_mhz
        self.set_freq(self.fc_mhz * 1e6)
        self.channel.set_timing_offset((1 + self.cfo_hz / (self.fc_mhz * 1e6)))
        self.ow_sink.fc_mhz = self.fc_mhz

    def get_tx_scale(self):
        return self.tx_scale

    def set_tx_scale(self, tx_scale):
        self.tx_scale = tx_scale
        self.ow_source.tx_scale = self.tx_scale
        self.channel.set_noise_voltage((self.tx_scale * 7478 / 32768 * 10 ** (-self.snr_db / 20)))

    def get_samp_rate(self):
        return self.samp_rate

    def set_samp_rate(self, samp_rate):
        self.samp_rate = samp_rate
        self.ow_source.samp_rate = self.samp_rate
        self.channel.set_frequency_offset((self.cfo_hz / self.samp_rate))
        self.ow_sink.samp_rate = self.samp_rate

    def get_freq(self):
        return self.freq

    def set_freq(self, freq):
        self.freq = freq



def argument_parser():
    description = 'openwifi IQ through a simulated channel (no USRP)'
    parser = ArgumentParser(description=description)
    parser.add_argument(
        "--snr-db", dest="snr_db", type=eng_float, default=eng_notation.num_to_str(float(25)),
        help="Set SNR (dB) [default=%(default)r]")
    parser.add_argument(
        "--cfo-hz", dest="cfo_hz", type=eng_float, default=eng_notation.num_to_str(float(3000)),
        help="Set CFO (Hz) [default=%(default)r]")
    parser.add_argument(
        "--files", dest="files", type=str, default='/home/ahmed/openwifi_work/results/image_mcs7_sgi_snr30/tx/iq/tx_*.txt',
        help="Set openofdm_tx IQ files [default=%(default)r]")
    parser.add_argument(
        "--outdir", dest="outdir", type=str, default='/home/ahmed/openwifi_work/results/gnuradio_sim',
        help="Set output folder [default=%(default)r]")
    parser.add_argument(
        "--max-packets", dest="max_packets", type=intx, default=0,
        help="Set packets (0 = all) [default=%(default)r]")
    return parser


def main(top_block_cls=ow_loop_sim, options=None):
    if options is None:
        options = argument_parser().parse_args()
    tb = top_block_cls(snr_db=options.snr_db, cfo_hz=options.cfo_hz, files=options.files, outdir=options.outdir, max_packets=options.max_packets)

    def sig_handler(sig=None, frame=None):
        tb.stop()
        tb.wait()

        sys.exit(0)

    signal.signal(signal.SIGINT, sig_handler)
    signal.signal(signal.SIGTERM, sig_handler)

    tb.start()

    tb.wait()


if __name__ == '__main__':
    main()
