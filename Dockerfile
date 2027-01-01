FROM rust:1-slim-trixie AS matcher
COPY matcher/Cargo.toml matcher/Cargo.lock /m/
COPY matcher/src /m/src
RUN cd /m && cargo test --release --locked -j 4 && cargo build --release --locked -j 4

# The models. Each download must be exactly the file that was tested
FROM python:3.13-slim-trixie AS matcher-model
RUN pip install --no-cache-dir onnx==1.24.0 onnxruntime==1.32.0 sympy==1.14.0
ADD --checksum=sha256:2a48ae86b3ef337ea47916915386180fe97ecbb73f0797b6f6b5550bb05c4979 https://huggingface.co/sentence-transformers/LaBSE/resolve/836121a0533e5664b21c7aacc5d22951f2b8b25b/onnx/model.onnx /labse/
ADD --checksum=sha256:f866c945fa2147ce4940c8ead0b4b20af4217e0f4664bd35f41c2a0967c4fe77 --chmod=644 https://huggingface.co/sentence-transformers/LaBSE/resolve/836121a0533e5664b21c7aacc5d22951f2b8b25b/2_Dense/model.safetensors /model/dense.safetensors
ADD --checksum=sha256:d09046654dc5151fc313613f16768b6ecc1e5e3bddbc9c8aca209a5f23fe3cd3 --chmod=644 https://huggingface.co/sentence-transformers/LaBSE/resolve/836121a0533e5664b21c7aacc5d22951f2b8b25b/tokenizer.json /model/
COPY matcher/prepare.py /
RUN python /prepare.py /labse/model.onnx /model && chmod 644 /model/*

FROM python:3.13-slim-trixie AS fast-model
ADD --checksum=sha256:433e7c4f034d87fbe2353161e05f18646d7999452f801a4e1f0378522b9850ab https://argos-net.com/v1/translate-en_zh-1_9.argosmodel /m.zip
RUN python -m zipfile -e /m.zip /m && cd /m/translate-en_zh-1_9 && rm -r stanza && mkdir /fast && mv /m/translate-en_zh-1_9 /fast/en-zh && chmod -R a+rX /fast

# What the matcher needs for the graphics card. ONNX Runtime comes without NVIDIA's libraries. The left out parts of
# cuDNN are never loaded for this model. Keep nvrtc and nvJitLink: without them it is 8 times slower
FROM python:3.13-slim-trixie AS card
RUN pip install --no-cache-dir --no-deps --target /w onnxruntime-gpu==1.32.0 nvidia-cublas==13.11.0.59 nvidia-cudnn-cu13==9.29.0.40 \
      nvidia-cuda-runtime==13.5.76 nvidia-curand==10.4.5.76 nvidia-cuda-nvrtc==13.5.79 nvidia-nvjitlink==13.5.79 \
 && mkdir /lib-card && find /w -name '*.so*' ! -name '*nvblas*' ! -name '*tensorrt*' ! -name '*pybind*' \
      ! -name 'libcudnn_adv*' ! -name 'libcudnn_cnn*' ! -name 'libcudnn_ext*' ! -name 'libcudnn_ops*' \( -path '*nvidia*' -o -name 'libonnxruntime*' \) -exec mv -t /lib-card {} + \
 && ln -s libonnxruntime.so.1.32.0 /lib-card/libonnxruntime.so

# The fast translator needs an older version of one of them
FROM python:3.13-slim-trixie AS card-fast
RUN pip install --no-cache-dir --no-deps --target /w nvidia-cublas-cu12==12.9.2.10 \
 && mkdir /lib-card && find /w -name '*.so*' ! -name '*nvblas*' -exec mv -t /lib-card {} +

FROM python:3.13-slim-trixie AS build
RUN pip install --no-cache-dir ctranslate2==4.9.5 sentencepiece==0.2.3
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
# Python, ffmpeg and the system libraries they load. The C and C++ ones are in the final image already
RUN set -e; pip uninstall -y pip; rm -rf /usr/local/lib/python3.13/ensurepip; ldconfig; mkdir -p /out/usr/local/bin; \
    { ldd /usr/bin/ffmpeg /usr/bin/ffprobe; find /usr/local/bin /usr/local/lib -type f \( -name '*.so*' -o -name python3.13 \) -exec ldd {} + 2>/dev/null || true; } \
      | awk '$2=="=>" && $3 ~ /^\// {print $3}' | sed -E 's#^/lib/#/usr/lib/#' | grep -v '^/usr/local/' \
      | grep -vE '/(libc|libm|libdl|libpthread|librt|libresolv|libutil|libmvec|libgcc_s|libstdc\+\+)\.so' | sort -u > /tmp/libs; \
    xargs cp -L --parents -t /out < /tmp/libs; \
    cp --parents -t /out /usr/bin/ffmpeg /usr/bin/ffprobe /etc/ld.so.cache; \
    cp -P /usr/local/bin/python /usr/local/bin/python3 /usr/local/bin/python3.13 /out/usr/local/bin/; cp -a /usr/local/lib /out/usr/local/; \
    mkdir -p -m 777 /out/app/data /out/app/cache

# No shell and no package manager
FROM gcr.io/distroless/cc-debian13
LABEL org.opencontainers.image.title="MultiSub" \
      org.opencontainers.image.description="Makes missing subtitles for films and shows, in more than one language" \
      org.opencontainers.image.source="https://github.com/Rycochet/MultiSub" \
      org.opencontainers.image.licenses="GPL-3.0-only"
COPY --link --from=build /out /
ENV LANG=C.UTF-8 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
# The biggest and least changing first, so that an update is a small download
COPY --link --from=card /lib-card /app/matcher/lib
COPY --link --from=card-fast /lib-card /app/fast-lib
COPY --link --from=matcher-model /model /app/matcher/model
COPY --link --from=fast-model /fast /app/fast
COPY --link --from=matcher /m/target/release/matcher /app/matcher/
COPY --link matcher/licences /app/matcher/licences
COPY --link app/*.py app/page.html ./
USER nonroot
EXPOSE 8080
HEALTHCHECK --interval=60s --timeout=10s --start-period=60s --retries=3 CMD ["/usr/local/bin/python", "/app/health.py"]
CMD ["/usr/local/bin/python", "/app/app.py"]
