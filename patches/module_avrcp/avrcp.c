/* Serve the player's track info to Bluetooth receivers over AVRCP. */
#include "module.h"

#define work_init   FN(void,0xbf077844,void*,void*)
#define work_submit FN(int,0xbf07791c,void*,void*,int)
/* Inlined into vendor(), these would add their stack frames to every request passed on. */
#define NOINLINE __attribute__((noinline))
#define WORK_Q ((void *)0xbfc293f8)
#define find_session FN(u8*,0xbf04cc58,void*)
struct reg { u32 *sess; u32 conn, due; u8 tid; };
struct tags { u16 secs; u8 title[73], artist[53], album[53], genre[53], track, tracks; };
/* The player fills one tags entry while replies use the other, so they never mix two tracks. */
struct meta {
	u32 work[10], tick[10]; struct reg track[2], status[2], position[2], settings[2], battery[2], end[2], start[2], list[2]; u32 pos, since;
	u8 playing, paused, known, cur, filling, mode, want, changed, charge, ended; struct tags tags[2];
	u32 ask; u8 asked, peer[6];
#ifdef TRACE
	struct trace *trace;
#endif
};
enum { PLAYBACK_STATUS = 1, TRACK_CHANGED, TRACK_END, TRACK_START, POSITION_CHANGED, BATTERY_CHANGED, SYSTEM_STATUS, SETTINGS_CHANGED, LIST_CHANGED, PLAYERS_CHANGED, ADDRESSED_PLAYER };
/* For the end of a song: not reached, to be announced with the next song, or announced. */
enum { NOT_ENDED, END_DUE, END_SENT };
enum { NOT_IMPLEMENTED = 8, ACCEPTED = 9, REJECTED = 10, STABLE = 12, CHANGED = 13, INTERIM = 15 };
enum { NO_PARAMETER = -1, INVALID_COMMAND = 0, INVALID_PARAMETER = 1, SUCCESS = 4, INVALID_PLAYER = 17 };
enum { STOPPED, PLAYING, PAUSED };
enum { NO, YES, CAN_ASK };
#define PLAYER_ID 1 /* the only player */
/* The player's own settings byte. Bit 7 marks it as a key number. */
enum { REPEAT_ALL = 2, REPEAT = 3, SHUFFLE = 0x10, IS_PAUSED = 0x20, IS_SETTINGS = 0x80 };
/* AVRCP's battery status, 0 for normal to 4 for full, is in the bits 2, 3 and 6. */
#define BATTERY(v) (((v) >> 2 & 3) | ((v) >> 4 & 4))
enum { REPEAT_ATTRIBUTE = 2, SHUFFLE_ATTRIBUTE = 3 };
#define NEVER 0x7fffffff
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

/* Every reader of the device name asks for this key by the same pointer. */
#define BT_NAME ((const char *)0xbf0ab9f8)
#define read_setting FN(int,0xbf056150,const char*,char*,int)

/* Replaces the settings lookup, so the name stored in the module's flash stays as it is. */
int get_setting(const char *key, char *out, int size)
{
	static const char name[] = "AGPTEK M3PL"; int i, n = read_setting(key, out, size);
	if (key != BT_NAME || n < (int)sizeof(name)) return n;
	for (i = 0; i < (int)sizeof(name); i++) out[i] = name[i];
	return sizeof(name);
}

/* The AVRCP Target service record, with the stock image's five attributes and four more: 5, 13, 0x100 and 0x102. */
struct element { u8 type; u32 size, total; const void *data; };
enum { UINT16 = 0x09, UINT32 = 0x0a, UUID16 = 0x19, TEXT = 0x25, SEQUENCE = 0x35 };
static const u16 public_browse_root = 0x1002;
static const struct element browse_group = { UUID16, 2, 3, &public_browse_root };
#define TEXT_ELEMENT(s) { TEXT, sizeof(s) - 1, sizeof(s) + 1, s }
static const u16 browsing_psm = 0x1b;
static const struct element browsing_l2cap[] = { { UUID16, 2, 3, (void *)0xbf0b014c }, { UINT16, 2, 3, &browsing_psm } };
static const struct element browsing_layers[] = { { SEQUENCE, 6, 8, browsing_l2cap }, { SEQUENCE, 6, 8, (void *)0xbf0b0100 } };
static const struct element browsing_channel = { SEQUENCE, 16, 18, browsing_layers };
const struct { u16 id; struct element value; } target_record[] = {
	{ 0x000, { UINT32, 4, 5, (void *)0xbfc27474 } },     /* record handle */
	{ 0x001, { SEQUENCE, 3, 5, (void *)0xbf0b0150 } },   /* service class */
	{ 0x004, { SEQUENCE, 16, 18, (void *)0xbf0b00e0 } }, /* protocols */
	{ 0x005, { SEQUENCE, 3, 5, &browse_group } },
	{ 0x009, { SEQUENCE, 8, 10, (void *)0xbf0b00a8 } },  /* profile version */
	{ 0x00d, { SEQUENCE, 18, 20, &browsing_channel } },  /* additional protocols */
	{ 0x100, TEXT_ELEMENT("AV Remote Control Target") }, /* service name */
	{ 0x102, TEXT_ELEMENT("AGPTEK") },                   /* provider name */
	{ 0x311, { UINT16, 2, 3, (void *)0xbf0b00a4 } },     /* supported features */
};

/* The value of an AVRCP setting: 1 is off, repeat has 2 for one song and 3 for all, shuffle has 2 for on. */
static u8 setting(u8 mode, u32 id) { return 1 + (id == REPEAT_ATTRIBUTE ? mode & REPEAT : mode / SHUFFLE); }

/* A connection starts as stopped, also if it opens after the sound has started. With a song loaded and no sound, it is paused.
 * The player's report of a pause counts more than the audio stream, which opens 2 seconds after connecting and carries silence. */
static u8 play_status(u8 *sess)
{
	struct meta *m = META;
	if (m && m->known && m->paused) return PAUSED;
	if (m && m->known && m->playing) return PLAYING;
	return sess[148] == STOPPED && m && m->known ? PAUSED : sess[148];
}

/* For the player list, whose channel knows only the link. */
int player_state(void *conn) { u8 *sess = find_session(conn); return sess ? play_status(sess) : STOPPED; }

static void run_clock(struct meta *m, int on)
{
	u32 now = uptime();
	if (on == m->playing) return;
	if (m->playing) m->pos += now - m->since;
	m->since = now; m->playing = on;
}

static u32 elapsed(struct meta *m) { return m->pos + (m->playing ? uptime() - m->since : 0); }

/* Milliseconds, 0xffffffff while the length is unknown. */
static NOINLINE u32 position(struct meta *m)
{
	u32 pos, len;
	if (!m || !m->known || !m->tags[m->cur].secs) return 0xffffffff;
	len = m->tags[m->cur].secs * 1000u; pos = elapsed(m);
	return pos > len ? len : pos;
}

/* shortcut: a skip within the last 2 seconds counts as the end, have the player report the end if that matters */
static int at_end(struct meta *m)
{
	u32 secs = m->tags[m->cur].secs;
	return m->known && secs && elapsed(m) + 2000 >= secs * 1000u;
}

static NOINLINE u8 *event_pdu(u8 *sess, int ctype, int event)
{
	static const u8 sizes[] = { 0, 2, 9, 1, 1, 5, 2, 2, 6, 1, 1, 5 };
	struct meta *m = META; u32 id = m && m->known ? 0 : 0xffffffff; u8 mode, *b = pdu_new(sess, 1, ctype, 0x31);
	if (!b) return b;
	add_be16(b + 8, sizes[event]);
	add_u8(b + 8, event);
	if (event == TRACK_CHANGED) { add_be32(b + 8, id); add_be32(b + 8, id); }
	else if (event == PLAYBACK_STATUS) {
		if (play_status(sess) == PLAYING) ((u8 *)sess)[148] = PLAYING; /* not for a poll, which must not replace the notice */
		add_u8(b + 8, play_status(sess));
	}
	else if (event == POSITION_CHANGED) add_be32(b + 8, position(m));
	else if (event == BATTERY_CHANGED) add_u8(b + 8, m ? m->charge : 0);
	else if (event == SYSTEM_STATUS) add_u8(b + 8, 0); /* on */
	else if (event == SETTINGS_CHANGED) {
		mode = m ? m->mode : REPEAT_ALL;
		add_u8(b + 8, 2);
		add_u8(b + 8, REPEAT_ATTRIBUTE); add_u8(b + 8, setting(mode, REPEAT_ATTRIBUTE));
		add_u8(b + 8, SHUFFLE_ATTRIBUTE); add_u8(b + 8, setting(mode, SHUFFLE_ATTRIBUTE));
	}
	else if (event == ADDRESSED_PLAYER) add_be32(b + 8, PLAYER_ID << 16); /* and a UID counter of 0: no browsing */
	return b;
}

static void remember(struct reg *r, u8 *sess, u32 due)
{
	if (r[1].sess == (u32 *)sess || (r->sess && r->sess != (u32 *)sess && !r[1].sess)) r++;
	r->conn = *(u32 *)sess; r->tid = sess[146]; r->due = due; r->sess = (u32 *)sess;
}

/* One change notice per registration, with the transaction label of that registration. */
static NOINLINE void send_change(struct reg *r, int event)
{
	u8 *sess = (u8 *)r->sess, *b, old;
	if (!sess) return;
	if (*r->sess == r->conn) {
		old = sess[146]; sess[146] = r->tid;
		b = event_pdu(sess, CHANGED, event);
		sess[146] = old;
		if (b) pdu_send(sess, b);
	}
	r->sess = 0;
}

static NOINLINE void send_changes(struct reg *r, int event) { send_change(r, event); send_change(r + 1, event); }

/* A new play state also ends the registration for the position. */
static NOINLINE void send_play_state(struct meta *m, u32 *sess)
{
	int i;
	for (i = 0; i < 2; i++) if (m->status[i].sess == sess) send_change(&m->status[i], PLAYBACK_STATUS);
	for (i = 0; i < 2; i++) if (m->position[i].sess == sess) send_change(&m->position[i], POSITION_CHANGED);
}

/* A receiver can register before the song or the player's report arrives, and the firmware may announce no change after that. */
static NOINLINE void correct_status(struct meta *m)
{
	u32 *sess; int i;
	for (i = 0; i < 2; i++)
		if ((sess = m->status[i].sess) && ((u8 *)sess)[148] != play_status((u8 *)sess)) send_play_state(m, sess);
}

static void notify(void *w)
{
	struct meta *m = META;
	if (m->ended == END_DUE) { m->ended = NOT_ENDED; send_changes(m->end, TRACK_END); }
	if (m->playing) correct_status(m); /* else the sound is about to start */
	send_changes(m->position, POSITION_CHANGED);
	send_changes(m->track, TRACK_CHANGED);
	send_changes(m->start, TRACK_START);
	/* The list of songs being played is only the current one, which 5.10 allows for a player that shares no list. */
	send_changes(m->list, LIST_CHANGED);
}

/* Sends new settings, a new battery status and the position notices that are due, then waits for the next one. */
static void tick(void *w)
{
	struct meta *m = META; u32 i, left, next = NEVER;
	u8 changed = m->changed;
	m->changed = 0;
	if (changed & 1) send_changes(m->settings, SETTINGS_CHANGED);
	if (changed & 2) send_changes(m->battery, BATTERY_CHANGED);
	if (changed & 4) send_changes(m->start, TRACK_START);
	if (changed & 8 && m->known) correct_status(m);
	for (i = 0; i < 2; i++) {
		if (!m->position[i].sess) continue;
		left = m->position[i].due - uptime();
		if ((int)left <= 0) send_change(&m->position[i], POSITION_CHANGED);
		else if (left < next) next = left;
	}
	if (m->ask) {
		left = m->ask - uptime();
		if ((int)left <= 0) { PAIRING_CALLBACKS = 0; m->ask = 0; }
		else if (left < next) next = left;
	}
	if (next < NEVER / 2) work_submit(WORK_Q, m->tick, next);
}

/* First use allocates; with too little memory left, the next call tries again. */
static struct meta *get_meta(void)
{
	struct meta *m = META; u32 i;
	if (!m && (m = try_malloc(sizeof(*m)))) {
		for (i = 0; i < sizeof(*m); i++) ((u8 *)m)[i] = 0;
		work_init(m->work, (void *)notify); work_init(m->tick, (void *)tick);
		m->mode = REPEAT_ALL;
		META = m;
	}
	return m;
}

/* Command 0x27, which the stock player ignores. The top bit tells code 000000 from none, and the zeros align the code. */
static void show_code(u8 *conn, u32 code)
{
	u8 p[11], i;
	p[0] = 0xaa; p[1] = 0; p[2] = 7; p[3] = 0x27; p[4] = p[5] = 0;
	for (i = 6, code |= 1u << 31; i < 10; i++, code >>= 8) p[i] = code;
	p[10] = uart_checksum(9, p + 1);
	uart_send(11, p);
}

static void ask_code(u8 *conn, u32 code)
{
	struct meta *m = META; int i;
	for (i = 0; i < 6; i++) m->peer[i] = conn[80 + i];
	m->asked = 1;
	show_code(conn, code);
}

static void cancel(u8 *conn) {}

/* The player sends CAN_ASK before it connects to a receiver, and the user's answer to a code.
 * At any other time a receiver pairs as in stock, since no screen of the player would ask. */
static NOINLINE void pairing_rx(struct meta *m, u8 v)
{
	/* display, entry, confirm, cancel, and three that stay empty */
	static void (*const callbacks[7])() = { show_code, 0, ask_code, cancel };
	u8 *conn;
	if (v == CAN_ASK) { m->asked = 0; m->ask = uptime() + 15000; PAIRING_CALLBACKS = callbacks; work_submit(WORK_Q, m->tick, 0); return; }
	if (!m->asked) return;
	m->asked = 0;
	if (!(conn = find_conn(m->peer))) return;
	if (v) accept_code(conn); else reject_code(conn);
	release_conn(conn);
}

/* Called for each UART command 0x31 (track info), with sub-ID and text still in the receive ring. */
void meta_rx(void *pkt)
{
	struct meta *m = get_meta(); struct tags *t; u8 *d; int i, n, max, sub = rx_byte(4, pkt);
	if (!m) return;
	if (sub == 0x10) { pairing_rx(m, rx_byte(5, pkt)); return; }
	n = (rx_byte(1, pkt) << 8 | rx_byte(2, pkt)) - 2;
	if (sub == 0xff) {
		if (!m->filling) return; /* the player repeats a command when it misses the answer */
		if (m->ended == END_SENT) m->ended = NOT_ENDED;
		else if (at_end(m)) m->ended = END_DUE;
		m->filling = 0; m->cur ^= 1; m->known = 1; m->pos = 0; m->since = uptime();
		work_submit(WORK_Q, m->work, 0);
		return;
	}
	t = &m->tags[!m->cur];
	if (!sub || !m->filling) { t->title[0] = t->album[0] = t->genre[0] = t->artist[0] = t->track = t->tracks = 0; t->secs = 0; m->filling = 1; }
	if (sub == 1) { if (n >= 2) t->secs = rx_byte(5, pkt) << 8 | rx_byte(6, pkt); return; }
	if (sub == 2) { d = t->title; max = 72; }
	else if (sub == 3) { d = t->album; max = 52; }
	else if (sub == 4) { d = t->genre; max = 52; }
	else if (sub == 5) { d = t->artist; max = 52; }
	else return;
	if (n > max) n = max;
	for (i = 0; i < n; i++) d[i] = rx_byte(5 + i, pkt);
	/* The patched player ends the genre early and puts the track number and count in the last two bytes.
	 * Its packet has 52 bytes, the stock player's has 20. */
	if (sub == 4 && n == 52 && !d[n - 3]) { t->track = d[n - 2]; t->tracks = d[n - 1]; }
	clean_utf8(d, n);
}

static NOINLINE void settings_rx(struct meta *m, u8 v)
{
	u8 mode = v & (SHUFFLE | REPEAT), charge = BATTERY(v);
	if (v & IS_PAUSED || !m->playing) m->changed |= 8;
	if (m->paused != (v & IS_PAUSED)) m->position[0].due = m->position[1].due = uptime();
	m->paused = v & IS_PAUSED;
	run_clock(m, !m->paused);
	/* AVRCP has no value for the player's repeat 3, which plays the start of each song. */
	if ((v & REPEAT) == REPEAT) mode = v & SHUFFLE;
	m->want = 0;
	if (mode != m->mode) m->changed |= 1;
	if (charge != m->charge) m->changed |= 2;
	m->mode = mode; m->charge = charge;
	if (m->changed) work_submit(WORK_Q, m->tick, 0);
}

/* Called for each UART command 0x32 (play position in seconds), sent when a receiver connects and after a seek.
 * The player's settings come as a position from 0xff00 on, over 18 hours. */
void position_rx(void *pkt)
{
	struct meta *m = get_meta(); u32 old, secs = rx_byte(4, pkt) << 8 | rx_byte(5, pkt);
	if (!m) return;
	if (secs >= 0xff00) { settings_rx(m, secs); return; }
	old = elapsed(m);
	m->pos = secs * 1000u; m->since = uptime();
	if (m->pos - old + 2000 <= 4000) return;
	m->position[0].due = m->position[1].due = m->since; /* a seek is reported at once */
	if (!at_end(m)) m->ended = NOT_ENDED;
	if (!secs) m->changed |= 4;
	work_submit(WORK_Q, m->tick, 0);
}

static const u8 *attr(struct tags *t, u32 id, u8 *num, u32 *len)
{
	const u8 *s = 0; u32 v = 0, n = 0;
	if (t) {
		if (id == 1) s = t->title;
		else if (id == 2) s = t->artist;
		else if (id == 3) s = t->album;
		else if (id == 6) s = t->genre;
		else if (id == 4) v = t->track;
		else if (id == 5) v = t->tracks;
		else if (id == 7) v = t->secs * 1000u;
		if (v) for (num[11] = 0, s = num + 11; v; v /= 10) *(u8 *)--s = '0' + v % 10;
	}
	if (s) while (s[n]) n++;
	*len = n; return s;
}

/* Replaces the firmware's sender (0xbf04c7ac), which labels every notice like the latest registration of any event. */
int play_state(u8 *sess, int state)
{
	struct meta *m = get_meta(); u8 status;
	if (!m) return old_play_state(sess, state);
	status = state == 7 && !m->paused ? PLAYING : state == 9 || m->known ? PAUSED : STOPPED;
	run_clock(m, status == PLAYING);
	if (sess[148] == status) return 0;
	sess[148] = status;
	if (status != PLAYING && !m->ended && at_end(m)) { m->ended = END_SENT; send_changes(m->end, TRACK_END); }
	send_play_state(m, (u32 *)sess);
	return 0;
}

static NOINLINE void send_play_status(u8 *sess)
{
	struct meta *m = META; u32 pos = position(m), len = pos; u8 *b = pdu_new(sess, 1, STABLE, 0x30);
	if (!b) return;
	if (pos != 0xffffffff) len = m->tags[m->cur].secs * 1000u;
	add_be16(b + 8, 9); add_be32(b + 8, len); add_be32(b + 8, pos); add_u8(b + 8, play_status(sess));
	pdu_send(sess, b);
}

static NOINLINE void answer(void *sess, int pdu, int ctype, int status)
{
	u8 *b = pdu_new(sess, 1, ctype, pdu);
	if (!b) return;
	add_be16(b + 8, status != NO_PARAMETER);
	if (status != NO_PARAMETER) add_u8(b + 8, status);
	pdu_send(sess, b);
}

/* s: seconds between notices. While paused there is nothing to time, and a new play state ends the registration. */
static NOINLINE void register_position(void *sess, u32 s)
{
	struct meta *m = get_meta(); u8 *b = event_pdu(sess, INTERIM, POSITION_CHANGED);
	if (!b) return;
	if (s > 0xffff) s = 0xffff;
	if (m) remember(m->position, sess, uptime() + (m->playing ? (s ? s : 1) * 1000 : NEVER));
	pdu_send(sess, b);
	if (m) work_submit(WORK_Q, m->tick, 0);
}

/* The only player and the system status never change, so there is nothing to remember. */
static NOINLINE void register_fixed(void *sess, int event)
{
	u8 *b = event_pdu(sess, INTERIM, event);
	if (b) pdu_send(sess, b);
}

static NOINLINE void register_play_status(void *sess, u8 *in)
{
	struct meta *m = get_meta();
	((u8 *)sess)[148] = play_status(sess);
	old_vendor(sess, in, 0);
	if (m) remember(m->status, sess, 0);
}

static NOINLINE void register_event(void *sess, int event)
{
	struct meta *m = get_meta(); u8 *b = event_pdu(sess, INTERIM, event);
	if (!b) return;
	if (m) remember(event == SETTINGS_CHANGED ? m->settings : event == BATTERY_CHANGED ? m->battery : event == TRACK_CHANGED ? m->track
		: event == TRACK_END ? m->end : event == TRACK_START ? m->start : m->list, sess, 0);
	pdu_send(sess, b);
}

/* Shuffle and repeat, the PDUs 0x11 to 0x14. A change goes to the player, which reports what it made of it. */
static NOINLINE void serve_settings(void *sess, const u8 *p, u32 inlen)
{
	static const u8 attributes[] = { 2, REPEAT_ATTRIBUTE, SHUFFLE_ATTRIBUTE }, repeats[] = { 3, 1, 2, 3 }, shuffles[] = { 2, 1, 2 };
	struct meta *m = get_meta(); const u8 *out = 0; u8 *b, values[5], mode = m ? m->mode : REPEAT_ALL;
	u32 i, id, v, pdu = p[6], n = inlen < 11 ? 0 : p[10];
	if (pdu == 0x11) out = attributes;
	else if (pdu == 0x12) out = n == REPEAT_ATTRIBUTE ? repeats : n == SHUFFLE_ATTRIBUTE ? shuffles : 0;
	else if (pdu == 0x13 && n && n <= 2 && inlen >= 11 + n) {
		for (i = 0; i < n; i++) {
			id = p[11 + i];
			if (id != REPEAT_ATTRIBUTE && id != SHUFFLE_ATTRIBUTE) break;
			values[1 + 2 * i] = id; values[2 + 2 * i] = setting(mode, id);
		}
		values[0] = n;
		if (i == n) out = values;
	} else if (pdu == 0x14 && n && inlen >= 11 + 2 * n) {
		if (m && m->want) mode = m->want;
		for (i = 0; i < n; i++) {
			id = p[11 + 2 * i]; v = p[12 + 2 * i] - 1;
			if (id == REPEAT_ATTRIBUTE && v <= REPEAT_ALL) mode = (mode & ~REPEAT) | v;
			else if (id == SHUFFLE_ATTRIBUTE && v <= 1) mode = (mode & ~SHUFFLE) | v * SHUFFLE;
			else break;
		}
		if (i == n) {
			mode |= IS_SETTINGS;
			if (m) m->want = mode;
			send_key(mode, 0);
			answer(sess, pdu, ACCEPTED, NO_PARAMETER);
			return;
		}
	}
	if (!out) { answer(sess, pdu, REJECTED, INVALID_PARAMETER); return; }
	if (!(b = pdu_new(sess, 1, STABLE, pdu))) return;
	n = pdu == 0x13 ? 1 + 2 * out[0] : 1 + out[0];
	add_be16(b + 8, n); add_mem(b + 8, out, n);
	pdu_send(sess, b);
}

/* p is the AV/C frame: the attribute count is at 18, the requested IDs follow. */
static NOINLINE void send_attributes(void *sess, const u8 *p, u32 inlen)
{
	struct meta *m = META; struct tags *t = m && m->known ? &m->tags[m->cur] : 0;
	u8 *b, *head, num[12]; void *sb; const u8 *s; u32 i, id, len, left, plen = 3, cnt = 0, n = inlen < 19 ? 0 : p[18];
	if (inlen < 19 + 4 * n) { answer(sess, 0x20, REJECTED, INVALID_PARAMETER); return; }
	if (!(b = pdu_new(sess, 1, STABLE, 0x20))) return;
	sb = b + 8; left = room(sb);
	/* Length and count are filled in last, so they match the text even if it changes meanwhile. */
	head = *(u8 **)sb + *(u16 *)(b + 12);
	add_be16(sb, 0); add_u8(sb, 0);
	for (i = 0; i < (n ? n : 7); i++) {
		id = n ? be32(p + 19 + 4 * i) : i + 1;
		s = attr(t, id, num, &len);
		if (!n && !len && id != 1) continue; /* the title is mandatory */
		if (plen + 8 + len > left) break;
		plen += 8 + len; cnt++;
		add_be32(sb, id); add_be16(sb, 0x6a); add_be16(sb, len);
		if (len) add_mem(sb, s, len);
	}
	head[0] = (plen - 2) >> 8; head[1] = plen - 2; head[2] = cnt;
	pdu_send(sess, b);
}

static NOINLINE void set_player(void *sess, const u8 *p, u32 inlen)
{
	if (inlen < 12) answer(sess, 0x60, REJECTED, INVALID_PARAMETER);
	else if (p[10] << 8 | (p[11] ^ PLAYER_ID)) answer(sess, 0x60, REJECTED, INVALID_PLAYER);
	else answer(sess, 0x60, ACCEPTED, SUCCESS);
}

/* Returns a command as not implemented, with its operands unchanged. */
static NOINLINE void not_implemented(void *sess, const u8 *p, u32 inlen)
{
	u8 *b = avctp_new(sess, 1);
	if (!b) return;
	if (inlen > room(b + 8)) inlen = room(b + 8);
	add_u8(b + 8, NOT_IMPLEMENTED);
	if (inlen > 1) add_mem(b + 8, p + 1, inlen - 1);
	pdu_send(sess, b);
}

/* The stock handler accepts every button. The player has play, stop, pause, next and previous (0x44-0x46, 0x4b, 0x4c). */
void pass_through(void *sess, u8 *in, int is_rsp)
{
	u8 *p = *(u8 **)(in + 8); u32 inlen = *(u16 *)(in + 12), key = inlen < 5 ? 9 : (p[3] & 0x7f) - 0x44;
	if (p[2] != 0x7c) { if (!is_rsp) not_implemented(sess, p, inlen); return; } /* any other opcode */
	if (!is_rsp && (p[0] || key > 8 || !(1 << key & 0x187))) not_implemented(sess, p, inlen);
	else old_pass_through(sess, in, is_rsp);
}

/* Without a receiver nothing reports a pause, so the clock would run on. The next connection can have the same address,
 * so its registrations must go.
 * shortcut: with two receivers the other one's position stops too, count the sessions if the player ever plays to two. */
void disconnected(void *sess)
{
	struct meta *m = META; struct reg *r;
	if (m) {
		run_clock(m, 0);
		for (r = m->track; r < m->list + 2; r++) if (r->sess == sess) r->sess = 0;
	}
	old_disconnected(sess);
}

/* Replaces the AVRCP vendor-command handler; anything it does not serve goes to the original. */
void vendor(void *sess, u8 *in, int is_rsp)
{
	u8 *p = *(u8 **)(in + 8); u32 inlen = *(u16 *)(in + 12);
	/* Another company's command, not the Bluetooth SIG's */
	if (!is_rsp && inlen >= 6 && (p[3] << 16 | p[4] << 8 | p[5]) != 0x1958) { not_implemented(sess, p, inlen); return; }
	if (!is_rsp && inlen >= 10) {
		if ((u32)(p[8] << 8 | p[9]) > inlen - 10) { answer(sess, p[6], REJECTED, INVALID_PARAMETER); return; }
		switch (p[6]) {
		case 0x10: *(u16 *)((u8 *)sess + 128) = (2 << ADDRESSED_PLAYER) - (1 << PLAYBACK_STATUS); break; /* 1 to 11 */
		case 0x31:
			if (inlen < 11) { answer(sess, 0x31, REJECTED, INVALID_PARAMETER); return; }
			if (p[10] == PLAYBACK_STATUS) { register_play_status(sess, in); return; }
			if (p[10] == POSITION_CHANGED && inlen >= 15) { register_position(sess, be32(p + 11)); return; }
			if (p[10] == POSITION_CHANGED) { answer(sess, 0x31, REJECTED, INVALID_PARAMETER); return; }
			if (p[10] == SYSTEM_STATUS || p[10] == PLAYERS_CHANGED || p[10] == ADDRESSED_PLAYER) { register_fixed(sess, p[10]); return; }
			if (p[10] >= TRACK_CHANGED && p[10] <= LIST_CHANGED) { register_event(sess, p[10]); return; }
			answer(sess, 0x31, REJECTED, INVALID_PARAMETER); return; /* also the volume, which is the receiver's */
		case 0x11: case 0x12: case 0x13: case 0x14: serve_settings(sess, p, inlen); return;
		case 0x20: send_attributes(sess, p, inlen); return;
		case 0x30: send_play_status(sess); return;
		case 0x18: answer(sess, p[6], ACCEPTED, NO_PARAMETER); return; /* the receiver's battery */
		case 0x60: set_player(sess, p, inlen); return;
		case 0x40: case 0x41: answer(sess, p[6], REJECTED, INVALID_PARAMETER); return; /* no reply is ever split */
		default: answer(sess, p[6], REJECTED, INVALID_COMMAND); return;
		}
	}
	old_vendor(sess, in, is_rsp);
}
