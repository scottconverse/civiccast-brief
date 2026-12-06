# CivicCast Brief pinned dependencies — MANIFEST

Everything the product downloads from the outside world on 2026-12-05, pinned by exact
version and SHA-256. Releases are pre-releases and are **not** Latest, so v1.0.0 stays Latest.
Branch: `pinned-deps`. Repo: https://github.com/scottconverse/civiccast-brief

## Releases

| Tag | Assets | What |
|---|---|---|
| `deps-python-20261205` | 114 | 112 Python wheels (Windows x86_64, CPython 3.12) + requirements-win-py312.txt + SHA256SUMS.txt |
| `deps-tools-20261205` | 6 | ffmpeg, uv, embeddable Python, yt-dlp, Whistle `needle.exe`, SHA256SUMS.txt |
| `deps-models-voice-20261205` | 6 | LFM3 GGUF + mmproj, Whisper small, Whistle model, LFM license, SHA256SUMS.txt |
| `deps-models-20261205` | 2 | pyannote diarization models (pinned 2026-12-05, before this manifest) |

## Restore

All commands run from the folder the assets were downloaded into. Every release ships a
`SHA256SUMS.txt`; check it first with `sha256sum -c SHA256SUMS.txt` (or Windows
`Get-FileHash`).

**Python (offline install of the product's dependencies):**

```
gh release download deps-python-20261205 -R scottconverse/civiccast-brief
py -3.12 -m venv venv
venv\Scripts\python -m pip install --no-index --find-links . -r requirements-win-py312.txt
```

**Tools:**

```
gh release download deps-tools-20261205 -R scottconverse/civiccast-brief
# ffmpeg: unzip ffmpeg-release-essentials.zip and put its bin\ on PATH
# uv:     unzip uv-x86_64-pc-windows-msvc.zip (uv.exe, uvx.exe)
# Python: unzip python-3.12.10-embed-amd64.zip, or let uv install 3.12
# yt-dlp: venv\Scripts\python -m pip install yt_dlp-2026.12.6-py3-none-any.whl
# needle: copy needle.exe to the Whistle models dir (speech/whistle_assets.py)
```

**Models:**

```
gh release download deps-models-voice-20261205 -R scottconverse/civiccast-brief
gh release download deps-models-20261205 -R scottconverse/civiccast-brief
# LFM3: copy the two .gguf files next to llama-tts; paths in audio/engines.py
#       (LFM3_MODEL / LFM3_MMPROJ) or a --config file
# Whisper small: copy whisper-small.pt into openai-whisper's cache, or pass its path
# Whistle: whistle.cact + needle.exe go in speech/whistle_assets.py's models dir
# pyannote: unzip civiccast-brief-models-hf-20261205.zip and set HF_HOME to its hf folder
```

## Python packages — `deps-python-20261205`

Exported from `uv.lock` with `uv export --frozen --no-dev --extra diarize --extra browser`.
`torch` is the PyPI Windows wheel 2.15.0 (CPU build). No CUDA torch build is pinned by the
project; the GPU voice PC uses its own 2.9.1+cu128 venv (not part of this install).

| Package | Version | License | SHA-256 |
|---|---|---|---|
| aiohappyeyeballs | 2.7.1 | PSF-2.0 | `9243213661e29250eb41368e5daa826fc017156c3b8a11440826b2e3ed376472` |
| aiohttp | 3.14.5 | Apache-2.0 AND MIT | `2cc38a4f2b516bef1714e690df87a0e043faf1a7693c82d860091684453d5111` |
| aiosignal | 1.4.0 | Apache 2.0 | `053243f8b92b990551949e63930a839ff0cf0b0ebbe0597b0f3fb19e1a0fe82e` |
| alembic | 1.20.1 | MIT | `9970712cfb81ea26c8658d378aaa5b8f6ff9146e5bb111d70497c164016cf598` |
| annotated-doc | 0.0.5 | MIT | `117bac03a25ede5df5440e855b32d556049ca169ead221505badf432fed4b101` |
| annotated-types | 0.8.0 | MIT | `f072f4d804ea359e4eaf198b1af7a8b0943881a87f31bb764f8bf219bb9419e0` |
| anyio | 4.16.0 | MIT | `c66ae634e0b8228396b801741beb3294326d4b6102f7bba4041c0dfb58c29026` |
| asteroid-filterbanks | 0.4.0 | MIT | `4932ac8b6acc6e08fb87cbe8ece84215b5a74eee284fe83acf3540a72a02eaf5` |
| attrs | 26.1.0 | MIT | `c647aa4a12dfbad9333ca4e71fe62ddc36f4e63b2d260a37a8b83d2f043ac309` |
| certifi | 2026.10.23 | MPL-2.0 | `e9b54de76e530bb6cf0ccd036787103acb58fd42ba930ea8bf948ddbaa2f61d1` |
| cffi | 2.1.1 | MIT-0 | `f53e442b08449d42821fa4a4fba000095af9f62742a500f978a9f557ec44339a` |
| charset-normalizer | 3.5.2 | MIT | `780fbe7cab297b81dad9fb8dc5eb003c0468ffb0d9e5f65068c53a34661a96bc` |
| click | 8.5.1 | BSD-3-Clause | `8bb5376d2006950386f8c6427613334a2acadc5f559cb80e638d00b4df957e37` |
| cloudpickle | 3.1.2 | BSD-3-Clause | `9acb47f6afd73f60dc1df93bb801b472f05ff42fa6c84167d25cb206be1fbf4a` |
| colorama | 0.4.6 | BSD License | `4f1d9991f5acc0ca119f9d443620b77f9d6b33703e51011c16baf57afb285fc6` |
| colorlog | 6.12.0 | MIT License | `30d392604e9110045a2c2aeefc27d7a017abbab63f3a8aee594eac0801df784e` |
| contourpy | 1.4.0 | BSD-3-Clause | `6e697d94e69f499ff6bebb899cae97a58d5d14f0e1fe9568b43a0248d2f9af8c` |
| cycler | 0.12.1 | Copyright (c) 2015, matplotlib project All rights reserved.  Redistrib | `85cef7cff222d8644161529808465972e51340599459b8ac3ccbac5a854e0d30` |
| einops | 0.8.2 | MIT | `54058201ac7087911181bfec4af6091bb59380360f069276601256a76af08193` |
| fastapi | 0.162.4 | MIT | `f093bc306d3958278d30ffd14f3834ca3d9b144fbb898ab5c9b652cf6e75f869` |
| filelock | 4.2.10 | MIT | `9479aaeb4db20b5a53e3da28493edd24720b66b8a0b84030aa56ccdf243d6857` |
| fonttools | 4.68.0 | MIT | `fedc183bdbc3fdbfbdca26e0e04566d089cbb404712509a4e824608e9304cc77` |
| frozenlist | 1.8.0 | Apache-2.0 | `34187385b08f866104f0c0617404c8eb08165ab1272e884abc89c112e9c00746` |
| fsspec | 2026.9.0 | BSD-3-Clause | `8dd6e646e99ea382bd85f97a45e6b526a442d79423a7dc673f1e2756d05fcb5f` |
| googleapis-common-protos | 1.76.0 | Apache-2.0 | `59e13344a9f3651aa201a03e2bee815a3bf43a4baf1f9ff8a9b62a840ce25fac` |
| greenlet | 3.5.6 | MIT AND PSF-2.0 | `7ac4abb3877c43af320392c664774eef6fa2cc063c79a55fc02d844a3cbe7395` |
| grpcio | 1.85.1 | Apache-2.0 | `eaad7e6aa9ac3aded4f6bc86a18bf2cff3de356f972bf32a5558df9788085b85` |
| h11 | 0.16.0 | MIT | `63cf8bbe7522de3bf65932fda1d9c2772064ffb3dae62d55932da54b31cb6c86` |
| hf-xet | 1.8.0 | Apache-2.0 | `92188598dedc1e1f5609bd718d4db8687a6c89915553912571e2f587892eecec` |
| httpcore | 1.0.9 | BSD-3-Clause | `2d400746a40668fc9dec9810239072b40b4484b640a8c38fd654a024c7a1bf55` |
| httpcore2 | 2.16.0 | BSD-3-Clause | `5c4358319f2602d984ad93182c9fee5160f22e9da7babdda870a5e7c4e2dc34f` |
| httpx | 0.28.1 | BSD-3-Clause | `d909fcccc110f8c7faf814ca82a9a4d816bc5a6dbfea25d6591d6985b8ba59ad` |
| httpx2 | 2.16.0 | BSD-3-Clause | `fd2c5d7909e8d86fe92d53020c310ca0e4e431b838c207c5754b9bbf0308d49a` |
| huggingface-hub | 2.4.0 | Apache-2.0 | `42ecfd93ede47bdd333daebbf66a32d7bfe2e18752754fe4d2d4f98a0179d801` |
| idna | 3.20 | BSD-3-Clause | `ab7ae7122974553370f0bdb919e1a960b2cd1bc1ef0276416d896db81c14582c` |
| jinja2 | 3.1.6 | BSD License | `85ece4451f492d0c13c5dd7c13a64681a86afae63a5f347908daf103ce6d2f67` |
| joblib | 1.6.0 | BSD-3-Clause | `3dbbf9f6e4b592a2357b854608e980fe6390d131d7a82f011a377ef2ebef7aba` |
| julius | 0.2.8 | MIT License | `6891235cbc355e629d839f87489bff8ca46e57a0e7cc35abb909c7a2aa538c25` |
| kiwisolver | 1.5.1 | ========================= | `06a6917674de9e0fe3f66f5430787f59a9f2ddb64af9b714eaec547e29ef5c19` |
| lightning | 2.6.6 | Apache-2.0 | `2bcbd6ee840071cd076c7dc9953d7ac1040df92f1c5fa76583aae644f037ab85` |
| lightning-utilities | 0.15.3 | Apache-2.0 | `6c55f1bee70084a1cbeaa41ada96e4b3a0fea5909e844dd335bd80f5a73c5f91` |
| mako | 1.4.3 | MIT | `723296007c870bfd6b3f0c3230dba7198096e5269297ebf5e4eff9e7ffa39d4f` |
| markdown-it-py | 4.2.0 | MIT License | `9f7ebbcd14fe59494226453aed97c1070d83f8d24b6fc3a3bcf9a38092641c4a` |
| markupsafe | 3.0.4 | BSD-3-Clause | `11935df9bf455ed0c04eb87bcd720f02b1fe5e02128a9430f23aed6f93336fc7` |
| matplotlib | 3.11.2 | License agreement for matplotlib versions 1.3.0 and later | `c5c1c68ee401fc98271263410f0e5ce88285abacf7627132914e8adf3d70ff43` |
| mdurl | 0.1.2 | MIT License | `84008a41e51615a49fc9966191ff91509e3c40b939176e643fd50a5c2196b8f8` |
| mpmath | 1.3.0 | BSD | `a0b2b9fe80bbcd81a6647ff13108738cfb482d481d826cc0e02f5b35e5c88d2c` |
| multidict | 7.2.1 | Apache-2.0 | `781ca5dfc2f1d58e47f52216a0c1c7e1ba91ce8aa235459e20de2d402af77fb3` |
| narwhals | 2.28.0 | MIT | `1f69d6385ec30e2fa6e1fdeb37c562ecabd0f713f6f3e3b58a668c5c9df9567f` |
| networkx | 3.7 | BSD-3-Clause | `e3fd2c13a7814cee3746340d8d7f8598a67f16a58bf47fb7f8793fab6efca1b0` |
| numpy | 2.5.4 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | `a7b1b6353e36a7e50de2973a38d705c88ee93adcf120673cee7f45a4a3fa223a` |
| opentelemetry-api | 1.45.2 | Apache-2.0 | `2cbd737377e710ee740d261c94e93fa0f08e6d037c18f17513cc0a2d94479a34` |
| opentelemetry-exporter-http-transport | 0.66b2 | Apache-2.0 | `fd5f5b490c099acda1cd7b909d5e8981436bf18cc8c6098d302d114c271720e9` |
| opentelemetry-exporter-otlp | 1.45.2 | Apache-2.0 | `52c8b9f268289c92c08b3a97f48c63d6e5c037f25ca1f6f29ef162fb78974afc` |
| opentelemetry-exporter-otlp-common | 0.66b2 | Apache-2.0 | `ace86efb75489f925f1ef809856ae5f0c7db534e4afdc624530222228b1236a5` |
| opentelemetry-exporter-otlp-proto-common | 1.45.2 | Apache-2.0 | `af483b24217028892f017096731b794b196b785025d2e6808874720fd0b05a80` |
| opentelemetry-exporter-otlp-proto-grpc | 1.45.2 | Apache-2.0 | `8a48d60835e90536846bd82de487bfbd81bccb5a1b3d0fb82edeea17db07395c` |
| opentelemetry-exporter-otlp-proto-http | 1.45.2 | Apache-2.0 | `6e4d025138829d0ee57946930c2ccad6491ad4d92a958e9c7eea69278fe60cfc` |
| opentelemetry-proto | 1.45.2 | Apache-2.0 | `03a7ca1b43f89fd5b965d5975902bb2515c0c86e2428b456836e9a6149c6235a` |
| opentelemetry-sdk | 1.45.2 | Apache-2.0 | `ff974ea70ee4f1d51e2ec152db37c2b626c7bf82bb3f7d86114fd8704e7199c6` |
| opentelemetry-semantic-conventions | 0.66b2 | Apache-2.0 | `4cbe61e5f9275d57ab31708446e7938ef4291ebbe6a7fca6f7a629c5acae87d8` |
| optuna | 5.0.0 | MIT License | `5fff892ae6baf4948c810c5b8635ec67e08efb0709b41cb73b14e30391d44720` |
| packaging | 26.3 | Apache-2.0 OR BSD-2-Clause | `d7193f7c8e4e93f444fde0262bf90af30e16fa0ad0ad44cb553c87339b23cd1c` |
| pandas | 3.1.1 | BSD-3-Clause | `eef35cb3f07dbc8e10e298b8a55ee4aa04d6511f27d5277f13c3df45d3bbef5c` |
| pillow | 13.0.0 | MIT-CMU | `ff3fe9eb621fbb9db4c4be33ab946f6bac5f98ab50ca8d3260503653656c961b` |
| playwright | 1.65.0 | Apache-2.0 | `ab22611318e8747477c949c81b055ee6e224ecedf66c2a794209c7fd0210a743` |
| primepy | 1.3 | MIT License | `5ed443718765be9bf7e2ff4c56cdff71b42140a15b39d054f9d99f0009e2317a` |
| propcache | 0.5.4 | Apache-2.0 | `98914de2c4d7f0f9f4a8c6ea4bf05841f4175796941e3ef7d47eb718f22311fb` |
| protobuf | 7.36.2 | 3-Clause BSD License | `a300819d441e078a5608c0d3c709796bb548136058fda017ae51d425b44fd353` |
| pyannote-audio | 4.0.7 | MIT (weSpeaker resnet.py: Apache-2.0) | `852ea15c4d85bc34773e618267603ffca6a521669a74d33742692cc67fc700d6` |
| pyannote-core | 6.1.0 |  | `44208a48a43d540b6a40c0ab07c1cb38c8deacfa3308de2608eb7dffa0e8cb88` |
| pyannote-database | 6.2.0 |  | `f807cd664e5079c4e9fd3def5e6d253492b64877598173bd2527b16df46c3aae` |
| pyannote-metrics | 4.2.0 |  | `4e933ed1d05e3ce76d5657e34f51c9a12362d148bf56decd4ea5051eed4f23db` |
| pyannote-pipeline | 4.1.0 |  | `0f0b303a5b7cea638ce2266f14a2ea539b8bb5441e336539f878cf8d8fb78dd6` |
| pyannoteai-sdk | 0.4.0 |  | `36a0175978e0427f27843d690eb4d1e8ec839009ea540516d6dfcdce749cd883` |
| pycparser | 3.12 | BSD-3-Clause | `a076f3f489b39b43ed13563a1dafe42447445bec2e294154ec5c57fcdda4c85e` |
| pydantic | 2.14.3 | MIT | `3f7b347782ab7e4cf4c798496ae3a82787d9f21ec12676a9c564355eeef8daa8` |
| pydantic-core | 2.50.4 | MIT | `ea2f61b0bc12f3592288503961b764579dea0658852d96a0b3d823614d808821` |
| pygments | 2.21.0 | BSD-2-Clause | `2363c69b61c4a97c838da3b130dcd6468f4848992b21a82f2a63ec34377137d9` |
| pyparsing | 3.3.3 | MIT | `ece8c00a69cf01b45d0b1dedabb469c90d8caf996d4fda40f147627a122849a4` |
| pypdf | 7.0.0 | BSD-3-Clause | `112a2c7cbabefd8dfe498f7a13977e575e762d58cdb0d832acb8886922602c6f` |
| python-dateutil | 4.0.0 | BSD-3-Clause | `a5e246f79eb80475e691bf93862cead98decd8a498cf53ba0516fcdc0f50dc1c` |
| python-multipart | 0.0.33 | Apache-2.0 | `8f16c07b36add9da6b2ee87d3efcaf0a45a6de9c3d0a5dd94e9ccf7675a7bc45` |
| pytorch-lightning | 2.6.6 | Apache-2.0 | `71f95c7b22f25c4f91cc659e1734bcdc6c69c8b66543f2ed2d78dbe29ce2f167` |
| pytorch-metric-learning | 3.0.2 | MIT | `cbb822f73b45462fa6e111507d0be085378418af703f654df45af44239dcd7f7` |
| pyyaml | 6.0.3 | MIT | `5fcd34e47f6e0b794d17de1b4ff496c00986e1c83f7ab2fb8fcfe9616ff7477b` |
| requests | 2.34.2 | Apache-2.0 | `2a0d60c172f83ac6ab31e4554906c0f3b3588d37b5cb939b1c061f4907e278e0` |
| rich | 15.0.0 | MIT | `33bd4ef74232fb73fe9279a257718407f169c09b78a87ad3d296f548e27de0bb` |
| safetensors | 0.8.0 | Apache Software License | `096ec1a98435df7beb08853bb5aa9081a84f23d0adc67ed1a0a10550f608373f` |
| scikit-learn | 1.9.1 | BSD-3-Clause | `4b59abb30618121cc46b45972d6bf53a7128b4df4cd346c6ca6f4d5f9031e49c` |
| scipy | 1.18.1 | Copyright (c) 2001-2002 Enthought, Inc. 2003, SciPy Developers. | `5e4d44984abc0020154ea81b247adeddcc3ac5527b975ff798bd1ba0adc513c2` |
| setuptools | 84.2.1 | MIT | `ca140b45d5325a9478f880e351484f62fef15f336462e449ca0c03c873d589c2` |
| sortedcontainers | 2.4.0 | Apache 2.0 | `a163dcaede0f1c021485e957a39245190e74249897e2ae4b2aa38595db237ee0` |
| soundfile | 0.14.0 | BSD 3-Clause License | `299491d3499460fb1b74bb4bd78b57ffc2d243a5fafa7b6ec1b264875c78453e` |
| sqlalchemy | 2.1.8 | MIT | `06ba41b90d1cf018cbe9a5474958dbdd2a72ec946ace8d314021d24e42ae2f39` |
| starlette | 1.10.0 | BSD-3-Clause | `478c0ab3b4ced6e82719849c118fa406f0278a3499c1a898cd15cd31bdc38ce4` |
| sympy | 1.14.0 | BSD | `e091cc3e99d2141a0ba2847328f5479b05d94a6635cb96148ccb3f34671bd8f5` |
| threadpoolctl | 3.8.0 | BSD-3-Clause | `f1b49c82704d50f13ffae019c727b0fa4f6791a58f48f06a09c45face1be66da` |
| torch | 2.15.0 | Apache-2.0 AND Apache-2.0 WITH LLVM-exception AND BSD-2-Clause AND BSD | `f2bd0a3709a7493a6ef2ac5a654111242a854439f7558f910b6b653b56f7504d` |
| torch-audiomentations | 0.12.0 | MIT | `1b80b91d2016ccf83979622cac8f702072a79b7dcc4c2bee40f00b26433a786b` |
| torch-pitch-shift | 1.2.5 | MIT License | `6f8500cbc13f1c98b11cde1805ce5084f82cdd195c285f34287541f168a7c6a7` |
| torchaudio | 2.11.1 | BSD License | `46ea71634d181f797370f046075ea982043c228b38d674fd7d9fc1c855a37b6a` |
| torchcodec | 0.17.0 | BSD-3-Clause | `0771bc114ff75a30f0ea8aa82cc7b259c518214eafe73fee2e606d745d77942b` |
| torchmetrics | 1.9.0 | Apache-2.0 | `bfdcbff3dd1d96b3374bb2496eb39f23c4b28b8a845b6a18c313688e0d2d9ca1` |
| tqdm | 4.70.1 | MPL-2.0 AND MIT | `c293e525e6fef9c20e8728fd4612df02a0aa31bb5fe91ecd93e123b1b7bffa73` |
| truststore | 0.10.5 | MIT | `9aaaedaefaf06d8b206278cf8b5012bc897f485a874503501e12d776df78951c` |
| typing-extensions | 4.16.0 | PSF-2.0 | `481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8` |
| typing-inspection | 0.4.5 | MIT | `bc210535442b39e1bf2805e0c7a17dfd6a4ace760c84c7f7d16245d23a6b1c39` |
| tzdata | 2026.6 | Apache-2.0 | `0a10eec6e13ef16b627fabed9a5f2ba61a62b1c67f327305f4e7e412a70b4aec` |
| urllib3 | 2.8.0 | MIT | `0cf3cae568d36aa9576b28dfb35f11328f1cb974ca7647d9475ebb86c75ac6e3` |
| uvicorn | 0.54.0 | BSD-3-Clause | `505bdb0f318731d45f1f712071fc781a8981f6847a31c902c9f5e652d4f67faf` |
| yarl | 1.25.1 | Apache-2.0 | `7d575b54cb3863ef9bc290ea4b009999d55dc237326131e4853cf33e888fee03` |
| civiccast-brief | 1.0.0 | Apache-2.0 | (the product itself, not pinned here) |

## Tools — `deps-tools-20261205`

| Asset | Version | License | SHA-256 |
|---|---|---|---|
| ffmpeg-release-essentials.zip | ffmpeg/ffprobe 9.1 essentials build | GPL-3.0 (source links at gyan.dev/ffmpeg/builds) | `b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd` |
| uv-x86_64-pc-windows-msvc.zip | uv 0.12.3 | Apache-2.0 OR MIT | `b23350c79e8ad0192b8124af13a0f17e8d4e4549524785e1aef389ae5a06990e` |
| python-3.12.10-embed-amd64.zip | CPython 3.12.10 | PSF-2.0 | `4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3` |
| yt_dlp-2026.12.6-py3-none-any.whl | yt-dlp 2026.12.6 | Unlicense | `68889fa4cd4a5fc89487cd0c53bb7e33ec1ec8213df249604a6a6bb7adde1992` |
| needle.exe | Whistle CLI windows-x86_64 rev 2ae11323dc00 | Apache-2.0 | `e8863ca0c06a47d406777077f1ba728b58e57d77fedff252dbe6827d588acc8c` |

## Models — `deps-models-voice-20261205` and `deps-models-20261205`

| Asset | Model / revision | License | SHA-256 |
|---|---|---|---|
| LFM3-Audio-2B-Q8_0.gguf | LiquidAI/LFM3-Audio-2B-GGUF Q8_0 | LFM Open License v1.0 | `d4e36902ba8f0ee7b333596030a59d650f88ac76660b4d9ba5ff77c3c2258fc0` |
| mmproj-LFM3-Audio-2B-Q8_0.gguf | same repo, audio projector | LFM Open License v1.0 | `2b6648b1fd48af16aa0877b0592b144d15070783673e038a379fdbc51d40e365` |
| whisper-small.pt | OpenAI Whisper small | MIT (openai/whisper) | `9ecf779972d90ba49c06d968637d720dd632c55bbf19d441fb42bf17a411e794` |
| whistle.cact | Cactus-Compute/whistle rev b358ddadd89b | Apache-2.0 | `b6e02f048568ac5d01a2042556c658061e699acbc0aa2a1439f52f3d461dffeb` |
| civiccast-brief-models-hf-20261205.zip | pyannote diarization models (3.1, segmentation-3.0, weSpeaker, community-1) | MIT / CC-BY-4.0 | `1e91f44902ccecf02370c19be2ae7cdac91beb91ad07757f1178d50a4425c9f8` |

The LFM license text (`LFM-OPEN-LICENSE-v1.0.txt`) ships in the voice release because the
license requires it to travel with the model.

## Not pinnable / not pinned

| Item | Why |
|---|---|
| Gemini TTS `gemini-3.8-flash-tts` + `gemini-3.8-flash-lite-tts` | Google hosted API; no artifact to copy |
| Ollama `deepseek-v4.1-flash:1017-cloud` | Ollama Cloud model served remotely; no local weights |
| Dia2-2B (`nari-labs/dia2`, torch 2.9.1+cu128 venv) | runs only on the separate GPU voice PC; not in this product's install |
| Chatterbox Turbo + reference WAVs | runs only on the separate GPU voice PC |
| Playwright browser download | the product drives the installed Google Chrome; no browser is downloaded |

Full per-item inventory, including where each is fetched from: `inventory.csv` in the
`cc-pin-deps-1` run folder.
