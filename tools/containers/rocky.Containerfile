FROM docker.io/rockylinux/rockylinux:10
RUN dnf -y install epel-release \
 && dnf -y install arm-none-eabi-binutils-cs binutils-mips64-linux-gnu bsdtar findutils gcc-mips64-linux-gnu python3-pip \
 && python3 -m pip install unicorn==2.1.4
