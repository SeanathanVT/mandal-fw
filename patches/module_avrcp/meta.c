/* Serve the player's track info to Bluetooth receivers over AVRCP. */
#include "module.h"

#define work_init   FN(void,0xbf077844,void*,void*)
#define work_submit FN(int,0xbf07791c,void*,void*,int)
/* Inlined into vendor(), these would add their stack frames to every request passed on. */
#define NOINLINE __attribute__((noinline))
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

/* First use allocates; with too little memory left, the next call tries again. */
static struct meta *get_meta(void)
{
	struct meta *m = META; u32 i;
	if (!m && (m = try_malloc(sizeof(*m)))) {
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

static NOINLINE void register_track_change(void *sess)
{
	struct meta *m; struct reg *r; u8 *b = track_pdu(sess, 15);
	if (!b) return;
	if ((m = get_meta())) {
		r = m->reg;
		if (r->sess && r->sess != sess && (r[1].sess == sess || !r[1].sess)) r++;
		r->conn = *(u32 *)sess; r->tid = ((u8 *)sess)[146]; r->sess = sess;
	}
	pdu_send(sess, b);
}

/* p is the AV/C frame: the attribute count is at 18, the requested IDs follow. */
static NOINLINE void send_attributes(void *sess, const u8 *p, u32 inlen)
{
	u8 *b, *head, num[12]; void *sb; const u8 *s; u32 i, id, len, left, plen = 3, cnt = 0, n = p[18];
	if (inlen < 19 + 4 * n || !(b = pdu_new(sess, 1, 12, 0x20))) return;
	sb = b + 8; left = room(sb);
	/* Length and count are filled in last, so they match the text even if it changes meanwhile. */
	head = *(u8 **)sb + *(u16 *)(b + 12);
	add_be16(sb, 0); add_u8(sb, 0);
	for (i = 0; i < (n ? n : 7); i++) {
		id = n ? be32(p + 19 + 4 * i) : i + 1;
		s = attr(META, id, num, &len);
		if (!n && !len) continue;
		if (plen + 8 + len > left) break;
		plen += 8 + len; cnt++;
		add_be32(sb, id); add_be16(sb, 0x6a); add_be16(sb, len);
		if (len) add_mem(sb, s, len);
	}
	head[0] = (plen - 2) >> 8; head[1] = plen - 2; head[2] = cnt;
	pdu_send(sess, b);
}

/* Replaces the AVRCP vendor-command handler; anything it does not serve goes to the original. */
void vendor(void *sess, u8 *in, int is_rsp)
{
	u8 *p = *(u8 **)(in + 8); u32 inlen = *(u16 *)(in + 12);
	if (!is_rsp && inlen >= 11) {
		if (p[6] == 0x10) *(u16 *)((u8 *)sess + 128) |= 1 << 2;
		if (p[6] == 0x31 && p[10] == 2) { register_track_change(sess); return; }
		if (p[6] == 0x20 && inlen >= 19) { send_attributes(sess, p, inlen); return; }
	}
	old_vendor(sess, in, is_rsp);
}
