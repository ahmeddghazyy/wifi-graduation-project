#!/usr/bin/env python3
"""Builds the "channel coding visible" version of the grc_arq link. Nothing in grc_arq is changed.

  wifi_phy_coded.grc : copy of grc_arq/wifi_phy_hier.grc where
      WiFi Mapper     -> Scrambler | CC Encoder (GNU Radio FEC) | Puncturer | Interleaver | Bits to Subcarriers
      WiFi Decode MAC -> Collect Symbols | Deinterleaver | Depuncturer | CC Decoder = Viterbi (GNU Radio FEC) | Descrambler + FCS
  arq_tx_coded.grc / arq_rx_coded.grc : copies of grc_arq/arq_tx.grc / arq_rx.grc that use wifi_phy_coded.
The Python blocks are read from blocks/*.py. Run: python3 build_coding_demo.py
"""
import copy, os, yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ARQ = os.path.join(HERE, "..", "grc_arq")
src = lambda f: open(os.path.join(HERE, "blocks", f)).read()


def block(name, bid, params, xy, comment=""):
    p = {"alias": "", "comment": comment, "affinity": "", "maxoutbuf": "0", "minoutbuf": "0"}
    p.update(params)
    return {"name": name, "id": bid, "parameters": p,
            "states": {"bus_sink": False, "bus_source": False, "bus_structure": None,
                       "coordinate": list(xy), "rotation": 0, "state": "enabled"}}


def epy(name, file, xy, comment, **params):
    return block(name, "epy_block", dict(_source_code=src(file), **params), xy, comment)


# ---------------------------------------------------------------- hier block
h = yaml.safe_load(open(os.path.join(ARQ, "wifi_phy_hier.grc")))
h["options"]["parameters"].update(id="wifi_phy_coded", title="WiFi PHY (channel coding visible)",
                                  description="grc_arq WiFi PHY with the channel coding as separate blocks")
SHIFT = 200
h["blocks"] = [b for b in h["blocks"] if b["id"] not in ("ieee802_11_mapper", "ieee802_11_decode_mac")]
for b in h["blocks"]:
    x, y = b["states"]["coordinate"]
    if y > 60:
        b["states"]["coordinate"] = [x, y + SHIFT]
    if b["name"] == "pad_source_1":
        b["states"]["coordinate"] = [16, 130]
    if b["name"] == "pad_sink_2":
        b["states"]["coordinate"] = [1560, 1320]
Y1, Y2 = 120, 1300
POLYS = "[109,79]"                       # = 133/171 octal of 802.11, bit order of GNU Radio (checked bit-exact)
h["blocks"] += [
    block("cc_enc", "variable_cc_encoder_def",
          dict(ndim="0", dim1="1", dim2="1", framebits="12500", k="7", rate="2", polys=POLYS, state_start="0",
               mode="fec.CC_TRUNCATED", padding="False"), (1260, 12),
          "802.11 convolutional code: K=7, rate 1/2, generators 133/171 (octal)"),
    block("cc_dec", "variable_cc_decoder_def",
          dict(value='"ok"', ndim="0", dim1="1", dim2="1", framebits="12500", k="7", rate="2", polys=POLYS,
               state_start="0", state_end="-1", mode="fec.CC_TRUNCATED", padding="False"), (1500, 12),
          "Viterbi decoder for the same code"),
    epy("tx1_scrambler", "tx_1_scrambler.py", (200, Y1), "TX coding 1/5: DATA field + scrambler", encoding="encoding"),
    block("tx2_cc_encoder", "fec_async_encoder", dict(encoder="cc_enc", mtu="3000", packed="False",
          rev_unpack="False", rev_pack="False"), (430, Y1), "TX coding 2/5: convolutional encoder, rate 1/2"),
    epy("tx3_puncturer", "tx_3_puncturer.py", (680, Y1), "TX coding 3/5: puncturing to 2/3 or 3/4"),
    epy("tx4_interleaver", "tx_4_interleaver.py", (880, Y1), "TX coding 4/5: interleaver"),
    epy("tx5_bits_to_subcarriers", "tx_5_bits_to_subcarriers.py", (1080, Y1), "TX coding 5/5: N_BPSC bits per subcarrier"),
    block("tx6_pdu_to_stream", "pdu_pdu_to_tagged_stream", dict(type="byte", tag="packet_len"), (1320, Y1),
          "to the OFDM modulator (same output as WiFi Mapper)"),
    epy("rx1_collect", "rx_1_collect_symbols.py", (120, Y2), "RX decoding 1/5: collect the symbols of a frame"),
    epy("rx2_deinterleaver", "rx_2_deinterleaver.py", (380, Y2), "RX decoding 2/5: deinterleaver"),
    epy("rx3_depuncturer", "rx_3_depuncturer.py", (600, Y2), "RX decoding 3/5: depuncturing (erasures) + soft values"),
    block("rx4_viterbi", "fec_async_decoder", dict(decoder="cc_dec", mtu="26000", packed="False", rev_pack="False"),
          (840, Y2), "RX decoding 4/5: Viterbi decoder"),
    epy("rx5_descrambler", "rx_5_descrambler.py", (1100, Y2), "RX decoding 5/5: descrambler + FCS (CRC-32) check"),
]
h["connections"] = [c for c in h["connections"] if "ieee802_11_mapper_0" not in c and "ieee802_11_decode_mac_0" not in c]
h["connections"] += [
    ["pad_source_1", "out", "tx1_scrambler", "in"],
    ["tx1_scrambler", "out", "tx2_cc_encoder", "in"],
    ["tx2_cc_encoder", "out", "tx3_puncturer", "in"],
    ["tx3_puncturer", "out", "tx4_interleaver", "in"],
    ["tx4_interleaver", "out", "tx5_bits_to_subcarriers", "in"],
    ["tx5_bits_to_subcarriers", "out", "tx6_pdu_to_stream", "pdus"],
    ["tx6_pdu_to_stream", "0", "digital_packet_headergenerator_bb_0", "0"],
    ["tx6_pdu_to_stream", "0", "ieee802_11_chunks_to_symbols_xx_0", "0"],
    ["ieee802_11_frame_equalizer_0", "0", "rx1_collect", "0"],
    ["rx1_collect", "out", "rx2_deinterleaver", "in"],
    ["rx2_deinterleaver", "out", "rx3_depuncturer", "in"],
    ["rx3_depuncturer", "out", "rx4_viterbi", "in"],
    ["rx4_viterbi", "out", "rx5_descrambler", "in"],
    ["rx5_descrambler", "out", "pad_sink_2", "in"],
]
yaml.safe_dump(h, open(os.path.join(HERE, "wifi_phy_coded.grc"), "w"), sort_keys=False, allow_unicode=True, width=200)

# ---------------------------------------------------------------- top flowgraphs
for name in ("arq_tx", "arq_rx"):
    g = yaml.safe_load(open(os.path.join(ARQ, name + ".grc")))
    g["options"]["parameters"]["id"] = name + "_coded"
    g["options"]["parameters"]["title"] = (g["options"]["parameters"].get("title") or name) + " (channel coding visible)"
    for b in g["blocks"]:
        if b["id"] == "wifi_phy_hier":
            b["id"] = "wifi_phy_coded"
        for k, v in b["parameters"].items():
            if isinstance(v, str) and "wifi_examples/grc_arq/" in v:
                b["parameters"][k] = v = v.replace("wifi_examples/grc_arq/", "wifi_examples/grc_coding_demo/")
            if name == "arq_rx" and isinstance(v, str) and "~/grc_arq/received" in v:   # RX results go to this folder
                b["parameters"][k] = v.replace("~/grc_arq/received", "/home/ahmed/Graduation Project 2/wifi_examples/grc_coding_demo/received")
    yaml.safe_dump(g, open(os.path.join(HERE, name + "_coded.grc"), "w"), sort_keys=False, allow_unicode=True, width=200)
print("written: wifi_phy_coded.grc, arq_tx_coded.grc, arq_rx_coded.grc")

# ---------------------------------------------------------------- report: add a CHANNEL CODING section
METRICS_PATCH = [
    ('        r["bits_head"] = "".join(format(b, "08b") for b in data[:32])\n',
     '        r["bits_head"] = "".join(format(b, "08b") for b in data[:32])\n'
     '        # channel coding numbers of this transfer (802.11 convolutional code, blocks in wifi_phy_coded)\n'
     '        sizes = [len(f[5]) + MAC_OVERHEAD for f, _ in data_fr] or [0]\n'
     '        psdu = max(set(sizes), key=sizes.count)\n'
     '        n_dbps, n_cbps = NDBPS[enc], 48 * BPSC[enc]\n'
     '        n_data = 16 + 8 * psdu + 6\n'
     '        n_sym = -(-n_data // n_dbps)\n'
     '        sym = lambda f: -(-(22 + 8 * (len(f[5]) + MAC_OVERHEAD)) // NDBPS[f[4]])\n'
     '        r["cc"] = dict(psdu=psdu, n_data=n_data, n_sym=n_sym, pad=n_sym * n_dbps - n_data, mother=2 * n_sym * n_dbps,\n'
     '                       coded=n_sym * n_cbps, n_cbps=n_cbps, frames=len(fr),\n'
     '                       psdu_bits=sum(8 * (len(f[5]) + MAC_OVERHEAD) for f in fr),\n'
     '                       coded_bits=sum(sym(f) * 48 * BPSC[f[4]] for f in fr))\n'),
    ('            "BIT ERRORS",\n',
     '            "CHANNEL CODING  (IEEE 802.11 OFDM; encoder and Viterbi decoder are GNU Radio FEC blocks)",\n'
     '            "  code              convolutional, K = 7 (64 states), generators 133/171 (octal), mother rate 1/2",\n'
     '            "  code rate         %s  (%s), puncturing: %s" % (CC_RATE[r["encoding"]], NAMES[r["encoding"]], CC_PUNCT[CC_RATE[r["encoding"]]]),\n'
     '            "  interleaver       block interleaver over %d coded bits (one OFDM symbol)" % r["cc"]["n_cbps"],\n'
     '            "  decoder           Viterbi, hard decision, erasures at the punctured places",\n'
     '            "  one data frame    PSDU %d bytes -> %d data bits (16 service + %d PSDU + 6 tail) + %d pad -> %d OFDM symbols" % (\n'
     '                r["cc"]["psdu"], r["cc"]["n_data"], 8 * r["cc"]["psdu"], r["cc"]["pad"], r["cc"]["n_sym"]),\n'
     '            "                    -> %d coded bits at rate 1/2 -> %d coded bits sent after puncturing" % (r["cc"]["mother"], r["cc"]["coded"]),\n'
     '            "  this transfer     %d frames received: %d PSDU bits carried in %d coded bits (%.2f coded bits per bit)" % (\n'
     '                r["cc"]["frames"], r["cc"]["psdu_bits"], r["cc"]["coded_bits"], r["cc"]["coded_bits"] / max(r["cc"]["psdu_bits"], 1)),\n'
     '            "BIT ERRORS",\n'),
    ('NAMES = (', 'CC_RATE = ("1/2", "3/4", "1/2", "3/4", "1/2", "3/4", "2/3", "3/4")\n'
                  'CC_PUNCT = {"1/2": "none", "2/3": "1 of every 4 coded bits removed", "3/4": "2 of every 6 coded bits removed"}\n'
                  'NAMES = ('),
    ('fig = Figure(figsize=(15, 9), dpi=100)', 'fig = Figure(figsize=(15, 11), dpi=100)'),
    ('gs = fig.add_gridspec(2, 3, height_ratios=[1, 1.15])', 'gs = fig.add_gridspec(2, 3, height_ratios=[1, 1.55])'),
]
g = yaml.safe_load(open(os.path.join(HERE, "arq_rx_coded.grc")))
for b in g["blocks"]:
    if b["id"] == "epy_block" and b["parameters"]["_source_code"].lstrip().startswith('"""Link Metrics'):
        code = b["parameters"]["_source_code"]
        for old, new in METRICS_PATCH:
            assert code.count(old) == 1, "metrics code changed, patch not applied: " + old[:50]
            code = code.replace(old, new)
        b["parameters"]["_source_code"] = code
        b["parameters"].pop("_io_cache", None)
yaml.safe_dump(g, open(os.path.join(HERE, "arq_rx_coded.grc"), "w"), sort_keys=False, allow_unicode=True, width=200)
print("arq_rx_coded.grc: Link Metrics report now has a CHANNEL CODING section")
