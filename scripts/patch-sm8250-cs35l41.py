#!/usr/bin/env python3
"""
Patch sound/soc/qcom/sm8250.c so TERTIARY_MI2S_RX configures ALL codec DAIs
(dual CS35L41 stereo amps on Redmi K40 alioth) with DAI fmt + SCLK sysclk,
preventing CS35L41 PLL lock timeout (Enable(1) failed: -110).

Current psyche already contains equivalent code in that branch; the precise
check below then reports that and leaves the source untouched.  The patch is
retained for older psyche_refs where the branch still handles one codec DAI.
"""
import re
import sys
from pathlib import Path

p = Path(sys.argv[1])
s = p.read_text()

# Only skip the TERTIARY_MI2S_RX startup block.  The macro also exists in
# other cases, so a file-wide grep would silently skip the fix.
tertiary = re.search(r"case TERTIARY_MI2S_RX:(?P<body>.*?)\bbreak;", s, re.S)
if tertiary and "for_each_rtd_codec_dais(rtd, i, codec_dai)" in tertiary.group("body"):
    print("sm8250.c already configures every codec DAI on TERTIARY_MI2S_RX")
    sys.exit(0)

old = """\tcase TERTIARY_MI2S_RX:
\t\tcodec_dai_fmt |= SND_SOC_DAIFMT_NB_NF | SND_SOC_DAIFMT_I2S;
\t\tsnd_soc_dai_set_sysclk(cpu_dai,
\t\t\tQ6AFE_LPASS_CLK_ID_TER_MI2S_IBIT,
\t\t\tMI2S_BCLK_RATE, SNDRV_PCM_STREAM_PLAYBACK);
\t\tsnd_soc_dai_set_fmt(cpu_dai, fmt);
\t\tsnd_soc_dai_set_fmt(codec_dai, codec_dai_fmt);
\t\tbreak;"""

new = """\tcase TERTIARY_MI2S_RX: {
\t\tint i;

\t\tcodec_dai_fmt |= SND_SOC_DAIFMT_NB_NF | SND_SOC_DAIFMT_I2S;
\t\tsnd_soc_dai_set_sysclk(cpu_dai,
\t\t\tQ6AFE_LPASS_CLK_ID_TER_MI2S_IBIT,
\t\t\tMI2S_BCLK_RATE, SNDRV_PCM_STREAM_PLAYBACK);
\t\tsnd_soc_dai_set_fmt(cpu_dai, fmt);
\t\tfor_each_rtd_codec_dais(rtd, i, codec_dai) {
\t\t\tsnd_soc_dai_set_fmt(codec_dai, codec_dai_fmt);
\t\t\tsnd_soc_dai_set_sysclk(codec_dai, 0, MI2S_BCLK_RATE,
\t\t\t\t\t       SND_SOC_CLOCK_IN);
\t\t\tsnd_soc_component_set_sysclk(codec_dai->component, 0, 0,
\t\t\t\t\t\t     MI2S_BCLK_RATE,
\t\t\t\t\t\t     SND_SOC_CLOCK_IN);
\t\t}
\t\tbreak;
\t}"""

assert old in s, "Could not find TERTIARY_MI2S_RX block in sm8250.c!"
p.write_text(s.replace(old, new, 1))
print("Patched sm8250.c for dual CS35L41 SCLK sysclk + fmt")
