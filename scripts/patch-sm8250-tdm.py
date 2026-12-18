#!/usr/bin/env python3
"""Configure TERTIARY_TDM_RX_0 backend in sound/soc/qcom/sm8250.c for Redmi K40 (alioth).

Redmi K40's dual CS35L41 stereo amplifiers sit on TERTIARY_TDM_RX_0 (two 16-bit
slots, DSP_A framing, inverted frame sync). This self-contained patcher works
cleanly on stock ACK 6.18 sm8250.c (both before and after patch-sm8250-cs35l41.py)
without depending on mainline 6.19's sm8250_codec_set_bclk() helper.
"""
import sys
from pathlib import Path

p = Path(sys.argv[1])
s = p.read_text(encoding="utf-8")

if "sm8250_is_tdm_dai" in s:
    print("sm8250.c already patched for alioth TERTIARY_TDM_RX_0")
    sys.exit(0)

# 1. Add TDM constants and helper after MI2S_BCLK_RATE
anchor_bclk = "#define MI2S_BCLK_RATE\t\t1536000\n"
tdm_defs = anchor_bclk + """
/* Alioth dual CS35L41 TDM framing: 2x 16-bit slots, active-low frame sync */
#define TDM_MAX_SLOTS\t\t8
#define TDM_SLOTS\t\t2
#define TDM_SLOT_WIDTH\t\t16
#define TDM_SLOT_MASK\t\t0x3

static bool sm8250_is_tdm_dai(int id)
{
\tswitch (id) {
\tcase PRIMARY_TDM_RX_0 ... QUINARY_TDM_TX_7:
\t\treturn true;
\tdefault:
\t\treturn false;
\t}
}
"""
if anchor_bclk not in s:
    sys.exit(f"ERROR: Could not find MI2S_BCLK_RATE in {p}")
s = s.replace(anchor_bclk, tdm_defs, 1)

# 2. Pin backend sample format to 16-bit for TDM streams in sm8250_be_hw_params_fixup()
anchor_fixup = """\tif (rtd->dai_link->compr_ops) {
\t\t/* This is a compressed stream, set format to S16_LE */
\t\tsnd_mask_set_format(fmt, SNDRV_PCM_FORMAT_S16_LE);
\t} else {"""
new_fixup = """\tif (rtd->dai_link->compr_ops) {
\t\t/* This is a compressed stream, set format to S16_LE */
\t\tsnd_mask_set_format(fmt, SNDRV_PCM_FORMAT_S16_LE);
\t} else if (sm8250_is_tdm_dai(snd_soc_rtd_to_cpu(rtd, 0)->id)) {
\t\tsnd_mask_set_format(fmt, TDM_SLOT_WIDTH == 32 ?
\t\t\t\t\t SNDRV_PCM_FORMAT_S32_LE :
\t\t\t\t\t SNDRV_PCM_FORMAT_S16_LE);
\t} else {"""
if anchor_fixup not in s:
    sys.exit(f"ERROR: Could not find sm8250_be_hw_params_fixup anchor in {p}")
s = s.replace(anchor_fixup, new_fixup, 1)

# 3. Add TERTIARY_TDM_RX_0 case in sm8250_snd_startup() right before default:
anchor_startup = """\tdefault:
\t\tbreak;
\t}

\treturn qcom_snd_sdw_startup(substream);"""
new_startup = """\tcase TERTIARY_TDM_RX_0: {
\t\tunsigned int bclk = TDM_SLOTS * TDM_SLOT_WIDTH * 48000;
\t\tint i;

\t\tcodec_dai_fmt |= SND_SOC_DAIFMT_DSP_A | SND_SOC_DAIFMT_NB_IF;
\t\tsnd_soc_dai_set_sysclk(cpu_dai,
\t\t\tQ6AFE_LPASS_CLK_ID_TER_TDM_IBIT,
\t\t\tbclk, SNDRV_PCM_STREAM_PLAYBACK);
\t\tsnd_soc_dai_set_fmt(cpu_dai, fmt);
\t\tfor_each_rtd_codec_dais(rtd, i, codec_dai) {
\t\t\tsnd_soc_dai_set_fmt(codec_dai, codec_dai_fmt);
\t\t\tsnd_soc_dai_set_sysclk(codec_dai, 0, bclk,
\t\t\t\t\t       SND_SOC_CLOCK_IN);
\t\t\tsnd_soc_component_set_sysclk(codec_dai->component, 0, 0,
\t\t\t\t\t\t     bclk, SND_SOC_CLOCK_IN);
\t\t}
\t\tbreak;
\t}
\tdefault:
\t\tbreak;
\t}

\treturn qcom_snd_sdw_startup(substream);"""
if anchor_startup not in s:
    sys.exit(f"ERROR: Could not find sm8250_snd_startup default anchor in {p}")
s = s.replace(anchor_startup, new_startup, 1)

# 4. Add sm8250_snd_hw_params() before sm8250_snd_prepare() and wire it into sm8250_be_ops
anchor_prepare = "static int sm8250_snd_prepare(struct snd_pcm_substream *substream)"
hw_params_fn = """static int sm8250_snd_hw_params(struct snd_pcm_substream *substream,
\t\t\t\tstruct snd_pcm_hw_params *params)
{
\tstruct snd_soc_pcm_runtime *rtd = snd_soc_substream_to_rtd(substream);
\tstruct snd_soc_dai *cpu_dai = snd_soc_rtd_to_cpu(rtd, 0);
\tunsigned int slot_offset[TDM_MAX_SLOTS];
\tstruct snd_soc_dai *codec_dai;
\tunsigned int rx_slot;
\tint i, ret;

\tif (!sm8250_is_tdm_dai(cpu_dai->id))
\t\treturn 0;

\tfor (i = 0; i < TDM_MAX_SLOTS; i++)
\t\tslot_offset[i] = i * (TDM_SLOT_WIDTH / 8);

\tret = snd_soc_dai_set_tdm_slot(cpu_dai, 0, TDM_SLOT_MASK,
\t\t\t\t       TDM_SLOTS, TDM_SLOT_WIDTH);
\tif (ret) {
\t\tdev_err(rtd->dev, "cannot set cpu TDM slots: %d\\n", ret);
\t\treturn ret;
\t}

\tret = snd_soc_dai_set_channel_map(cpu_dai, 0, NULL, 2, slot_offset);
\tif (ret) {
\t\tdev_err(rtd->dev, "cannot set cpu channel map: %d\\n", ret);
\t\treturn ret;
\t}

\tfor_each_rtd_codec_dais(rtd, i, codec_dai) {
\t\tif (i >= 2)
\t\t\tbreak;

\t\tret = snd_soc_dai_set_tdm_slot(codec_dai, 0, TDM_SLOT_MASK,
\t\t\t\t\t       TDM_SLOTS, TDM_SLOT_WIDTH);
\t\tif (ret && ret != -ENOTSUPP) {
\t\t\tdev_err(rtd->dev, "cannot set %s TDM slots: %d\\n",
\t\t\t\tcodec_dai->name, ret);
\t\t\treturn ret;
\t\t}

\t\trx_slot = i;
\t\tret = snd_soc_dai_set_channel_map(codec_dai, 0, NULL, 1, &rx_slot);
\t\tif (ret && ret != -ENOTSUPP) {
\t\t\tdev_err(rtd->dev, "cannot set %s channel map: %d\\n",
\t\t\t\tcodec_dai->name, ret);
\t\t\treturn ret;
\t\t}
\t}

\treturn 0;
}

""" + anchor_prepare
if anchor_prepare not in s:
    sys.exit(f"ERROR: Could not find sm8250_snd_prepare in {p}")
s = s.replace(anchor_prepare, hw_params_fn, 1)

anchor_ops = """static const struct snd_soc_ops sm8250_be_ops = {
\t.startup = sm8250_snd_startup,"""
new_ops = """static const struct snd_soc_ops sm8250_be_ops = {
\t.startup = sm8250_snd_startup,
\t.hw_params = sm8250_snd_hw_params,"""
if anchor_ops not in s:
    sys.exit(f"ERROR: Could not find sm8250_be_ops in {p}")
s = s.replace(anchor_ops, new_ops, 1)

p.write_text(s, encoding="utf-8")
print(f"Patched {p}: alioth TERTIARY_TDM_RX_0 dual-CS35L41 backend enabled")
