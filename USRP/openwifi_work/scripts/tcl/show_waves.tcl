set d /dot11_tb/dot11_inst
add_wave_divider "Detection"
add_wave $d/power_trigger $d/short_preamble_detected $d/long_preamble_detected $d/state
add_wave_divider "L-SIG / HT-SIG"
add_wave $d/legacy_sig_stb $d/legacy_rate $d/legacy_len $d/ht_sig_stb $d/ht_mcs $d/ht_len $d/ht_sgi $d/ht_sig_crc_ok
add_wave_divider "Decoded bytes"
add_wave $d/byte_out_strobe $d/byte_out $d/byte_count
add_wave_divider "Result"
add_wave $d/fcs_out_strobe $d/fcs_ok
