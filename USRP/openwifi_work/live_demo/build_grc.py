#!/usr/bin/env python3
"""live_loopback.grc = wifi_examples/wifi_loopback.grc (not changed) + a spectrum plot; starts at 16-QAM 1/2, SNR 25 dB."""
import yaml
d = yaml.safe_load(open("/home/ahmed/Graduation Project 2/wifi_examples/wifi_loopback.grc"))
d["options"]["parameters"].update(id="live_loopback", title="WiFi TX -> channel -> RX (simulation, no USRP)")
new = dict(encoding="4", snr="25", pdu_length="300", interval="100")
for b in d["blocks"]:
    if b["name"] in new: b["parameters"]["value"] = new[b["name"]]
    # no printing of every packet: the GRC console kept it all and grew by about 18 MB/s
    if b["id"] == "blocks_message_debug": b["states"]["state"] = "disabled"
    if b["id"] == "ieee802_11_parse_mac": b["parameters"]["debug"] = "False"
st = dict(bus_sink=False, bus_source=False, bus_structure=None, rotation=0, state="enabled")
d["blocks"].append(dict(name="spectrum", id="qtgui_freq_sink_x", states=dict(st, coordinate=[1100, 40]), parameters=dict(
    type="complex", name='"Spectrum at the receiver"', fftsize="1024", fc="0", bw="10e6", gui_hint="4,0,1,2",
    average="0.1", ymin="-90", ymax="10", update_time="0.10", grid="True")))
d["connections"].append(["pfb_arb_resampler_xxx_0", "0", "spectrum", "0"])
yaml.safe_dump(d, open("live_loopback.grc", "w"), sort_keys=False)
