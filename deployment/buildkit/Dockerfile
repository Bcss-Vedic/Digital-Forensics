# docker build --platform linux/amd64 --build-arg BUILD_HOME=<absolute-dir-inside-image> -t <image-tag> deployment/buildkit
# BUILD_HOME is any absolute directory inside the image. In deploy_config.toml set
# [build] linux_python = <BUILD_HOME>/buildenv/bin/python and wheelhouse = <BUILD_HOME>/wheelhouse.
FROM ubuntu:24.04
ARG BUILD_HOME
RUN case "$BUILD_HOME" in /?*) ;; *) echo "pass --build-arg BUILD_HOME=<absolute-dir-inside-image>" >&2; exit 1;; esac
COPY . ${BUILD_HOME}/kit/
RUN find "$BUILD_HOME/kit" -type f -exec sed -i 's/\r$//' {} + \
 && bash "$BUILD_HOME/kit/setup_build_env.sh" "$BUILD_HOME" \
 && rm -rf "$BUILD_HOME/kit" \
 && apt-get clean
