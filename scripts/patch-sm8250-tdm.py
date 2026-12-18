#!/usr/bin/env python3
"""Configure TERTIARY_TDM_RX_0 backend in sound/soc/qcom/sm8250.c for Redmi K40 (alioth).

Redmi K40's dual CS35L41 stereo amplifiers sit on TERTIARY_TDM_RX_0 (two 16-bit
slots, DSP_A framing, inverted frame sync). Supports BOTH:
  - android17-6.18-lts (where sm8250_snd_hw_params() was removed by the SoundWire refactor)
  - android17-6.18     (where sm8250_snd_hw_params() already exists)
Works cleanly both before and after patch-sm8250-cs35l41.py, and is idempotent.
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

# 2. Add TERTIARY_TDM_RX_0 startup case before default:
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

# 3. Add TDM slot helper and hook it into sm8250_snd_hw_params()
tdm_helper = """static int sm8250_snd_set_tdm_hw_params(struct snd_soc_pcm_runtime *rtd,
\t\t\t\t\t      struct snd_soc_dai *cpu_dai)
{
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
"""

hw_params_existing = """static int sm8250_snd_hw_params(struct snd_pcm_substream *substream,
\t\t\t\tstruct snd_pcm_hw_params *params)
{
\tstruct snd_soc_pcm_runtime *rtd = snd_soc_substream_to_rtd(substream);
\tstruct snd_soc_dai *cpu_dai = snd_soc_rtd_to_cpu(rtd, 0);
\tstruct sm8250_snd_data *pdata = snd_soc_card_get_drvdata(rtd->card);

\treturn qcom_snd_sdw_hw_params(substream, params, &pdata->sruntime[cpu_dai->id]);
}"""

anchor_prepare = "static int sm8250_snd_prepare(struct snd_pcm_substream *substream)"

if hw_params_existing in s:
    # android17-6.18 layout: preserve qcom_snd_sdw_hw_params()
    hw_params_wrapped = tdm_helper + """
static int sm8250_snd_hw_params(struct snd_pcm_substream *substream,
\t\t\t\tstruct snd_pcm_hw_params *params)
{
\tstruct snd_soc_pcm_runtime *rtd = snd_soc_substream_to_rtd(substream);
\tstruct snd_soc_dai *cpu_dai = snd_soc_rtd_to_cpu(rtd, 0);
\tstruct sm8250_snd_data *pdata = snd_soc_card_get_drvdata(rtd->card);
\tint ret;

\tret = sm8250_snd_set_tdm_hw_params(rtd, cpu_dai);
\tif (ret)
\t\treturn ret;

\treturn qcom_snd_sdw_hw_params(substream, params, &pdata->sruntime[cpu_dai->id]);
}"""
    s = s.replace(hw_params_existing, hw_params_wrapped, 1)
elif anchor_prepare in s and "sm8250_snd_hw_params(" not in s:
    # android17-6.18-lts layout: sm8250_snd_hw_params() does not exist yet
    hw_params_lts = tdm_helper + """
static int sm8250_snd_hw_params(struct snd_pcm_substream *substream,
\t\t\t\tstruct snd_pcm_hw_params *params)
{
\tstruct snd_soc_pcm_runtime *rtd = snd_soc_substream_to_rtd(substream);
\tstruct snd_soc_dai *cpu_dai = snd_soc_rtd_to_cpu(rtd, 0);

\treturn sm8250_snd_set_tdm_hw_params(rtd, cpu_dai);
}

""" + anchor_prepare
    s = s.replace(anchor_prepare, hw_params_lts, 1)
else:
    sys.exit(f"ERROR: Could not find sm8250_snd_hw_params or sm8250_snd_prepare anchor in {p}")

# 4. Ensure sm8250_be_ops wires .hw_params = sm8250_snd_hw_params
if ".hw_params = sm8250_snd_hw_params," not in s:
    anchor_ops = """static const struct snd_soc_ops sm8250_be_ops = {
\t.startup = sm8250_snd_startup,"""
    if anchor_ops not in s:
        sys.exit(f"ERROR: Could not find sm8250_be_ops in {p}")
    s = s.replace(anchor_ops, anchor_ops + "\n\t.hw_params = sm8250_snd_hw_params,", 1)

p.write_text(s, encoding="utf-8")
print(f"Patched {p}: alioth TERTIARY_TDM_RX_0 dual-CS35L41 backend enabled")
