/* Diagnostic image: meta plus a log in RAM of pairing steps, AVRCP messages, volume commands and play states.
 * It also tells receivers that the player can compare a pairing code, and accepts every code.
 * Request: GetElementAttributes with identifier "MNDT" + big-endian entry number.
 * Reply: that number, the clock and the entry count, big-endian, then up to PAGE entries.
 * The log holds no song text, addresses, keys or codes. Read by tools/module_trace.py. */
#define TRACE
#define vendor meta_vendor
#define meta_rx meta_store
#define play_state meta_play_state
#include "meta.c"
#undef vendor
#undef meta_rx
#undef play_state

#define l2cap_send FN(int,0xbf069250,u8*,u8*)
#define get_volume FN(int,0xbf05d8d0,int)
#define set_volume FN(int,0xbf05d920,int,int)
#define send_volume_event FN(void,0xbf00fa88,int)
#define pull FN(u8*,0xbf07010c,void*,int)
#define accept_code FN(int,0xbf066318,u8*)
#define old_code FN(void,0xbf066824,u8*,u32)
#define ENTRIES 96
#define PAGE 15 /* keeps the reply within the size of a dump.c reply */
struct entry { u32 ms; u8 kind, count, data[10]; };
struct trace { u32 total, reading; struct entry e[ENTRIES]; };
enum { COMMAND_IN, RESPONSE_IN, OUT, VOLUME_GET, VOLUME_SET, VOLUME_EVENT, TAGS, PLAY_STATE, PAIRING };

/* A polling receiver repeats the same few messages, so repeats raise a counter, but never across
 * a new song, a play state or a volume command, whose order in the log matters. */
static NOINLINE void add(struct trace *t, int kind, const u8 *data)
{
	struct entry *e; u32 i, back;
	if (!t) return;
	for (back = 1; (kind <= OUT ? data[1] != 0x50 : kind == PLAY_STATE) && back <= 4 && back <= t->total; back++) {
		e = &t->e[(t->total - back) % ENTRIES];
		for (i = 0; i < 10 && e->data[i] == data[i]; i++);
		if (i == 10 && e->kind == kind) { if (e->count < 255) e->count++; return; }
		if (e->kind > OUT) break;
	}
	e = &t->e[t->total++ % ENTRIES];
	e->ms = uptime(); e->kind = kind; e->count = 1;
	for (i = 0; i < 10; i++) e->data[i] = data[i];
}

static NOINLINE void add_event(int kind, int a, int b)
{
	u8 data[10] = { a, b }; struct meta *m = META;
	if (m) add(m->trace, kind, data);
}

/* Only AVRCP messages and pairing steps allocate, so that a module without a connection keeps its memory for an upgrade. */
static NOINLINE struct trace *get_trace(void)
{
	struct meta *m = get_meta();
	if (!m) return 0;
	if (!m->trace && (m->trace = try_malloc(sizeof(*m->trace)))) m->trace->total = m->trace->reading = 0;
	return m->trace;
}

/* p is an AV/C frame. */
static NOINLINE void add_frame(int kind, const u8 *p, u32 n)
{
	struct trace *t; u8 data[10]; u32 i;
	if (n < 10 || p[2] || (p[3] << 16 | p[4] << 8 | p[5]) != 0x1958 || !(t = get_trace()) || t->reading) return;
	for (i = 0; i < 8; i++) data[2 + i] = 10 + i < n ? p[10 + i] : 0;
	data[0] = p[0] & 15; data[1] = p[6];
	if (p[6] == 0x20 && data[0] < 8) { /* count and requested IDs */
		data[2] = n > 18 ? p[18] : 0;
		for (i = 0; i < 7; i++) data[3 + i] = i < data[2] && 22 + 4 * i < n ? p[22 + 4 * i] : 0;
	} else if (p[6] == 0x20) { /* count and length */
		data[3] = p[8]; data[4] = p[9];
		for (i = 5; i < 10; i++) data[i] = 0;
	}
	add(t, kind, data);
}

/* Replaces the call that hands every outgoing AVRCP message to L2CAP; an AVCTP header comes first. */
int trace_send(u8 *sess, u8 *b)
{
	add_frame(OUT, *(u8 **)(b + 8) + 3, *(u16 *)(b + 12) - 3);
	return l2cap_send(sess, b);
}

int trace_get_volume(int a) { int v = get_volume(a); add_event(VOLUME_GET, v, 0); return v; }
int trace_set_volume(int a, int want) { int v = set_volume(a, want); add_event(VOLUME_SET, want, v); return v; }
void trace_volume_event(int v) { add_event(VOLUME_EVENT, v, 0); send_volume_event(v); }

void meta_rx(void *pkt)
{
	if (rx_byte(4, pkt) == 0xff) add_event(TAGS, 0, 0);
	meta_store(pkt);
}

int play_state(u8 *sess, int state)
{
	add_event(PLAY_STATE, state, 0);
	return meta_play_state(sess, state);
}

/* Replaces the call that takes the header off every controller event. s holds a data pointer first.
 * Logs the event code and at most three bytes that are no address, key or code. */
u8 *trace_hci(u8 **s, int n)
{
	u8 *p = *s, code = p[0], data[10]; int at = 0, i;
	if (code == 3 || code == 6 || code == 8 || code == 0x36) at = 2; /* status */
	else if (code == 5) at = 5; /* reason */
	else if (code == 0x18) at = 24; /* key type */
	else if (code == 0x32) at = 8; /* abilities, out-of-band data, requirements */
	else if (code != 0x16 && code != 0x17 && code != 0x31 && code != 0x33 && code != 0x3b) return pull(s, n);
	for (i = 0; i < 10; i++) data[i] = 0;
	data[0] = code;
	for (i = 0; at && i < (code == 0x32 ? 3 : 1) && at + i < p[1] + 2; i++) data[1 + i] = p[at + i];
	add(get_trace(), PAIRING, data);
	return pull(s, n);
}

/* shortcut: the user sees the code on the receiver only, until the player can show it and ask. */
void trace_code(u8 *conn, u32 code)
{
	if (conn[86] != 1) { old_code(conn, code); return; } /* no comparison: accepted as in stock */
	conn[88] = 4; /* the method: compare */
	accept_code(conn);
}

static NOINLINE void send_page(void *sess, u32 from)
{
	struct trace *t = get_trace(); u32 n = 0; u8 *b;
	if (!t || !(b = pdu_new(sess, 1, STABLE, 0x20))) return;
	if (from < t->total) n = t->total - from < PAGE ? t->total - from : PAGE;
	add_be16(b + 8, 12 + n * sizeof(struct entry));
	add_be32(b + 8, from); add_be32(b + 8, uptime()); add_be32(b + 8, t->total);
	for (; n; n--) add_mem(b + 8, &t->e[from++ % ENTRIES], sizeof(struct entry));
	t->reading = 1;
	pdu_send(sess, b);
	t->reading = 0;
}

void vendor(void *sess, u8 *in, int is_rsp)
{
	u8 *p = *(u8 **)(in + 8); u32 n = *(u16 *)(in + 12);
	if (!is_rsp && n >= 19 && p[6] == 0x20 && be32(p + 10) == 0x4d4e4454) { send_page(sess, be32(p + 14)); return; }
	add_frame(is_rsp ? RESPONSE_IN : COMMAND_IN, p, n);
	meta_vendor(sess, in, is_rsp);
}
