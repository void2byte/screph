# Flowers mini

300 real RGB photographs, 60 per class: daisy, dandelion, roses, sunflowers, tulips. Images retain their aspect ratio and are resized to at most 320 pixels per side, then encoded as JPEG quality 90. Source filenames and hashes are recorded in manifest.json. LICENSE contains the original CC-BY-2.0 terms and per-image photographer attribution (look up source_path).

Reproduce with scripts/prepare_flowers_demo.py and the pinned official archive. No TensorFlow dependency is required. This is an educational subset, not a benchmark.
