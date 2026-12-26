/* Serve the player's track info to Bluetooth receivers over AVRCP. */
#include "module.h"

#define work_init   FN(void,0xbf077844,void*,void*)
#define work_submit FN(int,0xbf07791c,void*,void*,int)
#define WORK_Q ((void *)0xbfc293f8)
struct reg { u32 *sess; u32 conn; u8 tid; };
struct meta {
	u32 work[16]; struct reg reg[2]; u16 secs;
	u8 title[73], artist[53], album[53], genre[21];
};
/* A 4-byte alignment gap after .bss; module_patch.py extends the startup clear over it. */
#define META (*(struct meta *volatile *)0xbfc2b53c)

/* The host sends UTF-8, but may cut a character short, keep a byte-order mark or
 * encode surrogates. Cleans in place; the result is never longer. */
static void clean_utf8(u8 *p, int n)
{
	u8 *d = p; int i, j, k, c;
	for (i = 0; i < n && (c = p[i]); i += k) {
		k = c < 0x80 ? 1 : c < 0xc2 ? 0 : c < 0xe0 ? 2 : c < 0xf0 ? 3 : c < 0xf5 ? 4 : 0;
		if (i + k > n) break;
		for (j = 1; j < k; j++) {
			if (!p[i + j]) goto end;
			if ((p[i + j] & 0xc0) != 0x80) k = 0;
		}
		if (k == 3 && c == 0xef && p[i + 1] == 0xbb && p[i + 2] == 0xbf) continue;
		/* shortcut: characters above U+FFFF (emoji) become '?', decode the pair if that matters */
		if (k == 3 && c == 0xed && p[i + 1] >= 0xa0) { if (p[i + 1] < 0xb0) *d++ = '?'; continue; }
		if (k == 3 && c == 0xe0 && p[i + 1] < 0xa0) k = 0;
		if (k == 4 && ((c == 0xf0 && p[i + 1] < 0x90) || (c == 0xf4 && p[i + 1] > 0x8f))) k = 0;
		if (!k) { *d++ = '?'; k = 1; continue; }
		for (j = 0; j < k; j++) *d++ = p[i + j];
	}
end:
	*d = 0;
}

static u8 *track_pdu(void *sess, int ctype)
{
	u8 *b = pdu_new(sess, 1, ctype, 0x31);
	if (b) { add_be16(b + 8, 9); add_u8(b + 8, 2); add_be32(b + 8, 0); add_be32(b + 8, 0); }
	return b;
}

static void notify(void *w)
{
	struct meta *m = META; struct reg *r; u8 *b, *tid, old; int i;
	for (i = 0; i < 2; i++) {
		r = &m->reg[i];
		if (!r->sess) continue;
		if (*r->sess == r->conn) {
			tid = (u8 *)r->sess + 146; old = *tid; *tid = r->tid;
			b = track_pdu(r->sess, 13);
			*tid = old;
			if (b) pdu_send(r->sess, b);
		}
		r->sess = 0;
	}
}

/* First use allocates; a failed allocation is retried on the next call. */
static struct meta *get_meta(void)
{
	struct meta *m = META; u32 i;
	if (!m && (m = z_malloc(sizeof(*m)))) {
		for (i = 0; i < sizeof(*m); i++) ((u8 *)m)[i] = 0;
		work_init(m->work, (void *)notify);
		META = m;
	}
	return m;
}

/* Called for each UART command 0x31 (track info), with sub-ID and text still in the receive ring. */
void meta_rx(void *pkt)
{
	struct meta *m = get_meta(); u8 *d; int i, n, max, sub = rx_byte(4, pkt);
	if (!m) return;
	n = (rx_byte(1, pkt) << 8 | rx_byte(2, pkt)) - 2;
	if (sub == 0) { m->title[0] = m->album[0] = m->genre[0] = m->artist[0] = 0; m->secs = 0; return; }
	if (sub == 0xff) { work_submit(WORK_Q, m->work, 0); return; }
	if (sub == 1) { if (n >= 2) m->secs = rx_byte(5, pkt) << 8 | rx_byte(6, pkt); return; }
	if (sub == 2) { d = m->title; max = 72; }
	else if (sub == 3) { d = m->album; max = 52; }
	else if (sub == 4) { d = m->genre; max = 20; }
	else if (sub == 5) { d = m->artist; max = 52; }
	else return;
	if (n > max) n = max;
	for (i = 0; i < n; i++) d[i] = rx_byte(5 + i, pkt);
	clean_utf8(d, n);
}

static const u8 *attr(struct meta *m, u32 id, u8 *num, u32 *len)
{
	const u8 *s = 0; u32 v, n = 0;
	if (m) {
		if (id == 1) s = m->title;
		else if (id == 2) s = m->artist;
		else if (id == 3) s = m->album;
		else if (id == 6) s = m->genre;
		else if (id == 7 && m->secs) {
			num[11] = 0; s = num + 11; v = m->secs * 1000u;
			while (v) { *(u8 *)--s = '0' + v % 10; v /= 10; }
		}
	}
	if (s) while (s[n]) n++;
	*len = n; return s;
}

/* Replaces the AVRCP vendor-command handler; anything it does not serve goes to the original. */
void vendor(void *sess, u8 *in, int is_rsp)
{
	u8 *p = *(u8 **)(in + 8), *b; void *sb; u8 num[12]; const u8 *s;
	u32 ids, id, n, len, plen, total = 1, cnt = 0, left; struct meta *m = META; int pass;
	u32 inlen = *(u16 *)(in + 12);
	if (!is_rsp && inlen >= 11) {
		if (p[6] == 0x10) *(u16 *)((u8 *)sess + 128) |= 1 << 2;
		if (p[6] == 0x31 && p[10] == 2) {
			if (!(b = track_pdu(sess, 15))) return;
			if ((m = get_meta())) {
				struct reg *r = m->reg;
				if (r->sess && r->sess != sess && (r[1].sess == sess || !r[1].sess)) r++;
				r->conn = *(u32 *)sess; r->tid = ((u8 *)sess)[146]; r->sess = sess;
			}
			pdu_send(sess, b); return;
		}
		if (p[6] == 0x20 && inlen >= 19) {
			n = p[18];
			if (inlen < 19 + 4 * n) return;
			if (!(b = pdu_new(sess, 1, 12, 0x20))) return;
			sb = b + 8; left = room(sb);
			for (pass = 0; pass < 2; pass++) {
				if (pass) { add_be16(sb, total); add_u8(sb, cnt); }
				plen = 3;
				for (ids = 0; ids < (n ? n : 7); ids++) {
					id = n ? (u32)p[19 + 4*ids] << 24 | p[20 + 4*ids] << 16 | p[21 + 4*ids] << 8 | p[22 + 4*ids] : ids + 1;
					s = attr(m, id, num, &len);
					if (!n && !len) continue;
					if (plen + 8 + len > left) break;
					plen += 8 + len;
					if (!pass) { total += 8 + len; cnt++; continue; }
					add_be32(sb, id); add_be16(sb, 0x6a); add_be16(sb, len);
					if (len) add_mem(sb, s, len);
				}
			}
			pdu_send(sess, b); return;
		}
	}
	old_vendor(sess, in, is_rsp);
}
