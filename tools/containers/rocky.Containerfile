FROM docker.io/rockylinux/rockylinux:10
RUN dnf -y install epel-release \
 && dnf -y install arm-none-eabi-binutils-cs binutils-mips64-linux-gnu bsdtar findutils gcc-mips64-linux-gnu git python3 \
 && python3 -m venv /opt/venv \
 && /opt/venv/bin/pip install unicorn==2.1.4
ENV PATH="/opt/venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
