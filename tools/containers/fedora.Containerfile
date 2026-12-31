FROM docker.io/library/fedora:45
RUN dnf -y install arm-none-eabi-binutils-cs binutils-mips64-linux-gnu bsdtar findutils gcc-mips64-linux-gnu python3-unicorn
