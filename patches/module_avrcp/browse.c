/* The AVRCP browsing channel (L2CAP PSM 0x1b, Enhanced Retransmission Mode), which only lists the one player.
 * At most one frame is under way in each direction. Linked apart from avrcp.c, over the module's self-test app. */
#include "module.h"

#define NOINLINE __attribute__((noinline))
#define create_pdu  FN(u8*,0xbf068394,void*,int)
#define release_pdu FN(void,0xbf06ffdc,void*)
#define l2cap_send  FN(void,0xbf044890,void*,int,void*)
#define buf_add     FN(u8*,0xbf070214,void*,int)
#define add_le16    FN(void,0xbf0702bc,void*,int)
#define lookup_rx   FN(u8*,0xbf044c10,void*,int)
#define old_register FN(int,0xbf0455d8,void*)
#define disconnect  FN(int,0xbf045634,void*)
#define work_init   FN(void,0xbf077844,void*,void*)
#define work_submit FN(int,0xbf07791c,void*,void*,int)
#define work_cancel FN(int,0xbf077870,void*)
#define set_bits    FN(int,0xbf073a68,void*,int)
#define get_bits    FN(int,0xbf073a2c,void*)
#define WORK_Q ((void *)0xbfc293f8)
#define SIGNAL_POOL ((void *)0xbfc25264) /* 56-byte buffers, too small for an answer */
/* Variables of the self-test app, cleared at startup and used by nothing else. */
#define SERVER ((u32 *)0xbfc25520)
#define BROWSER (*(struct browser *volatile *)0xbfc25570)
#ifdef LOG_BROWSING
#define LOG(step, p, n) FN(void,LOG_BROWSING,int,const void*,int)(step, p, n)
#else
#define LOG(step, p, n)
#endif
enum { WANTED, AGREED, OPENED, CLOSED, ASKED, ANSWERED };

enum { PSM = 0x1b, MTU = 335, TRANSMIT = 5, RETRANSMIT_MS = 2000, MONITOR_MS = 12000 };
enum { MODE_OPTION = 4, RETRANSMISSION = 3, UNACCEPTABLE = 1 };
enum { CONFIGURING = 2, CONNECTED = 3 }; /* channel states */
enum { ACKNOWLEDGED = 1, REQUEST_AGREED = 2 }; /* channel flags: our request, the receiver's */
/* Bits of a frame's control field, and a supervisory frame's function. */
enum { SUPERVISORY = 1, REJECT = 4, NOT_READY = 8, FUNCTION = 12, POLL = 0x10, FINAL = 0x80, SEGMENT = 0xc000 };
enum { INVALID_PARAMETER = 1, SUCCESS = 4, INVALID_SCOPE = 10, OUT_OF_RANGE = 11, INVALID_PLAYER = 17, NOT_BROWSABLE = 18 };
enum { SET_BROWSED_PLAYER = 0x70, GET_FOLDER_ITEMS, CHANGE_PATH, GET_ITEM_ATTRIBUTES, GET_NUMBER_OF_ITEMS = 0x75, SEARCH = 0x80, GENERAL_REJECT = 0xa0 };

struct browser {
	u8 chan[80]; /* first, so that the firmware's pointer to the channel is a pointer to this */
	u32 ops[8], timer[10]; void *conn;
	u8 up, sent, received, tries, polling, busy, transmit, len, pending_len;
	u8 frame[56], pending[56];
};

static int le16(const u8 *p) { return p[0] | p[1] << 8; }
static u8 *be(u8 *d, u32 v, int n) { while (n--) *d++ = v >> 8 * n; return d; }
static NOINLINE void copy(u8 *d, const u8 *s, int n) { while (n--) *d++ = *s++; }

static int crc(int c, const u8 *p, int n)
{
	int i;
	for (; n--; p++) for (c ^= *p, i = 0; i < 8; i++) c = c & 1 ? c >> 1 ^ 0xa001 : c >> 1;
	return c;
}

static NOINLINE void send_frame(struct browser *b, int control, int n)
{
	u8 *buf = create_pdu(0, 12), *d; u16 head[3]; int c;
	if (!buf) return;
	/* The wait for a buffer lets the receive thread run, which may have closed the channel. */
	if (!b->conn) { release_pdu(buf); return; }
	head[0] = n + 4; head[1] = *(u16 *)(b->chan + 68); head[2] = control | b->received << 8;
	c = crc(crc(0, (u8 *)head, 6), b->frame, n);
	d = buf_add(buf + 8, n + 4);
	copy(d, (u8 *)(head + 2), 2);
	copy(d + 2, b->frame, n);
	d[n + 2] = c; d[n + 3] = c >> 8;
	l2cap_send(b->conn, head[1], buf);
}

static NOINLINE void send_ready(struct browser *b, int bits) { send_frame(b, SUPERVISORY | bits, 0); }

static NOINLINE void send_answer(struct browser *b)
{
	b->polling = 0;
	send_frame(b, b->sent << 1, b->len);
	work_submit(WORK_Q, b->timer, RETRANSMIT_MS);
}

/* Sends the unacknowledged answer again if the receiver lacks it, else one that waits. Returns 0 if there is none to send. */
static NOINLINE int send_next(struct browser *b, int lacking)
{
	if (b->busy || (b->len ? !lacking : !b->pending_len)) return 0;
	if (!b->len) {
		copy(b->frame, b->pending, b->len = b->pending_len);
		b->pending_len = b->tries = 0;
	}
	send_answer(b);
	return 1;
}

/* The answer is not acknowledged: ask for that, and give up after the receiver's own limit. */
static void expired(void *w)
{
	struct browser *b = BROWSER;
	if (!b->up || !b->len) return;
	if (b->tries++ >= b->transmit) { disconnect(b->chan); return; }
	b->polling = 1;
	send_ready(b, POLL);
	work_submit(WORK_Q, b->timer, MONITOR_MS);
}

/* From the status on: UID counter, one item, a player of 39 bytes with ID 1, type audio. Its features are the five
 * buttons that work and "advanced control", which stands for everything beyond buttons. */
static const u8 player[] = { SUCCESS, 0, 0, 0, 1, 1, 0, 39, 0, 1, 1, 0, 0, 0, 0, 0,
	0, 0, 0, 0, 0, 0x87, 1, 4, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0x6a, 0, 11, 'A', 'G', 'P', 'T', 'E', 'K', ' ', 'M', '3', 'P', 'L' };
enum { PLAY_STATE = 15 };
static const u8 one_player[] = { SUCCESS, 0, 0, 0, 0, 0, 1 };
_Static_assert(6 + sizeof(player) <= sizeof(((struct browser *)0)->frame), "answer is too long");

static int is_browsing(int pdu)
{
	return (pdu >= SET_BROWSED_PLAYER && pdu <= GET_ITEM_ATTRIBUTES) || pdu == GET_NUMBER_OF_ITEMS || pdu == SEARCH;
}

/* 0 or an error. p is the parameters, n is negative if some are missing. */
static NOINLINE int check(int pdu, const u8 *p, int n)
{
	if (n < 1) return INVALID_PARAMETER;
	if (pdu == SET_BROWSED_PLAYER) return n < 2 ? INVALID_PARAMETER : p[0] || p[1] != 1 ? INVALID_PLAYER : NOT_BROWSABLE;
	if (pdu != GET_FOLDER_ITEMS && pdu != GET_NUMBER_OF_ITEMS) return NOT_BROWSABLE;
	if (p[0]) return p[0] > 3 ? INVALID_SCOPE : NOT_BROWSABLE;
	if (pdu == GET_NUMBER_OF_ITEMS) return 0;
	if (n < 10) return INVALID_PARAMETER;
	return be32(p + 1) ? OUT_OF_RANGE : 0; /* the first wanted item, and there is only number 0 */
}

/* Prepares the answer to one command, unless another still waits. */
static NOINLINE void answer(struct browser *b, const u8 *in, int n)
{
	u8 *d = b->pending; const u8 *from = 0; int size = 1, status = 0;
	if (n < 3 || in[0] & 2 || b->pending_len) return;
	LOG(ASKED, in + 3, n - 3);
	d[0] = in[0] | 2; d[1] = in[1]; d[2] = in[2];
	if (in[1] != 0x11 || in[2] != 0x0e) { d[0] |= 1; b->pending_len = 3; return; } /* not AVRCP */
	d[3] = n > 3 && is_browsing(in[3]) ? in[3] : GENERAL_REJECT;
	if (d[3] != GENERAL_REJECT) status = check(d[3], in + 6, n < 6 || n - 6 < (in[4] << 8 | in[5]) ? -1 : in[4] << 8 | in[5]);
	d[6] = status;
	if (!status && d[3] == GET_FOLDER_ITEMS) from = player, size = sizeof(player);
	if (!status && d[3] == GET_NUMBER_OF_ITEMS) from = one_player, size = sizeof(one_player);
	be(d + 4, size, 2);
	if (from) copy(d + 6, from, size);
	if (from == player) d[6 + PLAY_STATE] = FN(int,PLAYER_STATE,void*)(b->conn);
	b->pending_len = 6 + size;
	LOG(ANSWERED, d + 3, 4);
}

/* A frame without data. */
static NOINLINE void supervise(struct browser *b, int control)
{
	if (control & POLL) send_ready(b, FINAL);
	b->busy = (control & FUNCTION) == NOT_READY;
	if (b->busy && control & FINAL) b->tries = 0; /* busy, but not gone */
	/* Rejected, selectively rejected, or still missing in the reply to our poll. */
	send_next(b, control & REJECT || (control & FINAL && b->polling));
}

static void receive(void *chan, u8 *buf)
{
	struct browser *b = chan; u8 *p = *(u8 **)(buf + 8); int n = *(u16 *)(buf + 12), control, number; u16 head[2];
	head[0] = n; head[1] = *(u16 *)(b->chan + 64);
	if (!b->up || n < 4 || crc(crc(0, (u8 *)head, 4), p, n - 2) != le16(p + n - 2)) return;
	control = le16(p); number = control >> 8 & 63;
	if (b->len && number == ((b->sent + 1) & 63)) { b->sent = number; b->len = 0; work_cancel(b->timer); }
	if (number != b->sent) { disconnect(b->chan); return; }
	if (control & SUPERVISORY) { supervise(b, control); return; }
	number = control >> 1 & 63;
	if (number == b->received) {
		if (control & SEGMENT) { disconnect(b->chan); return; } /* a command never needs more than one frame */
		b->received = (number + 1) & 63;
		answer(b, p + 2, n - 4);
	} else if (number != ((b->received - 1) & 63)) { send_ready(b, REJECT); return; }
	if (!send_next(b, control & FINAL && b->polling)) send_ready(b, 0);
}

static void opened(void *chan) { ((struct browser *)chan)->up = 1; LOG(OPENED, 0, 0); }

static void closed(void *chan)
{
	struct browser *b = chan;
	b->up = 0; b->conn = 0;
	work_cancel(b->timer);
	LOG(CLOSED, 0, 0);
}

static int accept(void *conn, void **chan)
{
	struct browser *b = BROWSER; u32 i;
	LOG(WANTED, 0, 0);
	if (!b) {
		if (!(b = try_malloc(sizeof(*b)))) return -12;
		for (i = 0; i < sizeof(*b); i++) ((u8 *)b)[i] = 0;
		b->ops[0] = (u32)opened; b->ops[1] = (u32)closed; b->ops[4] = (u32)receive;
		work_init(b->timer, (void *)expired);
		BROWSER = b;
	}
	if (b->conn) return -12;
	for (i = 0; i < sizeof(b->chan); i++) b->chan[i] = 0;
	b->sent = b->received = b->polling = b->busy = b->len = b->pending_len = 0;
	*(u32 **)(b->chan + 4) = b->ops; *(u16 *)(b->chan + 66) = MTU;
	b->conn = conn; *chan = b;
	return 0;
}

static const u8 wanted[] = { MODE_OPTION, 9, RETRANSMISSION, 1, TRANSMIT, 0, 0, 0, 0, MTU & 255, MTU >> 8 };

/* Replaces the call that writes the frame size into a configuration request. No other channel has this size. */
void request_mode(void *net, int size)
{
	add_le16(net, size);
	if (size == MTU) add_mem(net, wanted, sizeof(wanted));
}

static NOINLINE u8 *find_mode(u8 *p, int n)
{
	u8 *found = 0; int i;
	for (i = 4; i + 2 <= n && i + 2 + p[i + 1] <= n; i += 2 + p[i + 1])
		if ((p[i] & 127) == MODE_OPTION && p[i + 1] == 9) found = p + i;
	return found;
}

/* Comes before the stock handler of configuration requests, which ignores the mode and agrees to anything.
 * Any other mode is refused here, as is this one on any other channel. Returns 0 to go on with the stock handler. */
int check_mode(void **signals, int ident, u8 *buf)
{
	u8 *p = *(u8 **)(buf + 8), *chan, *o, *r, *d; struct browser *b = BROWSER; int n = *(u16 *)(buf + 12), i, ours, agreed;
	if (n < 4) return 1;
	if (!(chan = lookup_rx(*signals, le16(p)))) return 0;
	o = find_mode(p, n); ours = b && chan == b->chan;
	if (!ours && (!o || !o[2])) return 0;
	agreed = ours && o && o[2] == RETRANSMISSION && le16(o + 9) >= 64;
	if (!(r = create_pdu(SIGNAL_POOL, 12))) return 1;
	d = buf_add(r + 8, 21);
	for (i = 0; i < 21; i++) d[i] = 0;
	d[0] = 5; d[1] = ident; d[2] = 17; copy(d + 4, chan + 68, 2); d[8] = agreed ? 0 : UNACCEPTABLE;
	copy(d + 10, agreed ? o : wanted, ours ? 11 : 2);
	if (agreed) {
		d[15] = RETRANSMIT_MS & 255; d[16] = RETRANSMIT_MS >> 8; d[17] = MONITOR_MS & 255; d[18] = MONITOR_MS >> 8;
		b->transmit = o[4] ? o[4] : 255;
	}
	LOG(AGREED, ((const u8[]){ !agreed, o ? o[2] : 0, ours }), 3);
	l2cap_send(*signals, 1, r);
	if (!agreed) return 1;
	set_bits(chan + 72, REQUEST_AGREED);
	if (get_bits(chan + 72) & ACKNOWLEDGED && chan[56] == CONFIGURING) { chan[56] = CONNECTED; opened(chan); }
	return 1;
}

/* Replaces the call that registers the AVRCP control channel. */
int register_channels(void *control)
{
	SERVER[0] = PSM; SERVER[1] = (u32)accept; SERVER[2] = 0;
	old_register(SERVER);
	return old_register(control);
}
