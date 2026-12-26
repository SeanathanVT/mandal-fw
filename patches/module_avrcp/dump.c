/* Backup image: returns raw flash over AVRCP. Exposes stored pairing keys, never leave it installed.
 * Request: GetElementAttributes with identifier "MNDL" + big-endian flash address.
 * Reply: the address, then 256 bytes. */
#include "module.h"

#define FLASH_SIZE 0x200000
#define CHUNK 256

static u32 be32(const u8 *p) { return (u32)p[0] << 24 | p[1] << 16 | p[2] << 8 | p[3]; }

void vendor(void *sess, u8 *in, int is_rsp)
{
	u8 *p = *(u8 **)(in + 8), *b, *d; u32 addr, *dev;
	if (is_rsp || *(u16 *)(in + 12) < 19 || p[6] != 0x20 || be32(p + 10) != 0x4d4e444c) {
		old_vendor(sess, in, is_rsp);
		return;
	}
	addr = be32(p + 14);
	if (addr > FLASH_SIZE - CHUNK || !(dev = get_device("xspi_nor")) || !(d = z_malloc(CHUNK))) return;
	((int (*)(u32 *, u32, u8 *, u32))((u32 *)dev[1])[1])(dev, addr, d, CHUNK);
	if ((b = pdu_new(sess, 1, 12, 0x20))) {
		add_be16(b + 8, 4 + CHUNK); add_be32(b + 8, addr); add_mem(b + 8, d, CHUNK);
		pdu_send(sess, b);
	}
	z_free(d);
}
