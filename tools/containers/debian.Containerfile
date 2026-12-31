FROM docker.io/library/debian:13
RUN apt-get update \
 && apt-get -y install --no-install-recommends binutils-arm-none-eabi ca-certificates curl gcc-mips64-linux-gnuabi64 libarchive-tools python3-pip \
 && python3 -m pip install --break-system-packages unicorn==2.1.4
