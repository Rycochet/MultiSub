The matcher is a Rust version of parts of these:

- [DuoSubs](https://github.com/CK-Explorer/DuoSubs) 1.2.0 by CK-Explorer, Apache 2.0 (`Apache-2.0.txt`): `src/load.rs` and `src/matching.rs`. Changed: written in Rust, asks the model in fewer calls, looks at the text to choose how to split, gives up when one cue has over 1,000 places to try, writes `<i>` instead of `{\i1}`.
- [fastdtw](https://github.com/slaypni/fastdtw) 0.3.4 by Kazuaki Tanida, MIT (`MIT-fastdtw.txt`): `fastdtw` in `src/matching.rs`.
- [pysubs2](https://github.com/tkarabela/pysubs2) 1.9.1 by Tomas Karabela, MIT (`MIT-pysubs2.txt`): reading `.srt` in `src/load.rs`.

The model is [LaBSE](https://huggingface.co/sentence-transformers/LaBSE) by Google, Apache 2.0. `prepare.py` splits it into files, and its layers are also kept in 16 bits.

The fast translator's model is the English to Chinese package 1.9 of [Argos Translate](https://github.com/argosopentech/argos-translate), from [OPUS-MT](https://github.com/Helsinki-NLP/OPUS-MT) by Jörg Tiedemann and Santhosh Thottingal, CC-BY 4.0. Its own notice is in `/app/fast/en-zh/README.md`.

Also in the image, each under its own terms: [CTranslate2](https://github.com/OpenNMT/CTranslate2) and [ONNX Runtime](https://github.com/microsoft/onnxruntime) (MIT), [SentencePiece](https://github.com/google/sentencepiece) (Apache 2.0), [FFmpeg](https://ffmpeg.org) from Debian (GPL), [Python](https://www.python.org) (PSF), and NVIDIA's CUDA libraries ([NVIDIA's licence](https://docs.nvidia.com/cuda/eula/index.html)).
