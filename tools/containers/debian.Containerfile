FROM docker.io/library/debian:13
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get -y install --no-install-recommends binutils-arm-none-eabi ca-certificates curl gcc-mips64-linux-gnuabi64 git libarchive-tools python3-venv \
 && python3 -m venv /opt/venv \
 && /opt/venv/bin/pip install unicorn==2.1.4
ENV PATH="/opt/venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
