from PIL import Image

img = Image.open("/Users/jillianwu/Documents/GTM_SDC-main/better_trigger_localize/Test_for_RL/sky_map_4e-06_135_300_self-defined_alpha-0p5_Ep100_slave_6bins_0503.png")
img = img.convert("RGB")
img.save("/Users/jillianwu/Documents/GTM_SDC-main/better_trigger_localize/Test_for_RL/No9_sky_map_4e-06_135_300_self-defined_alpha-0p5_Ep100_slave_6bins_0503.pdf")