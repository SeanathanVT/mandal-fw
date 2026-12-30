/* Functions inside the A09/A16 module firmware 7.7.0_2211110908 (zephyr.bin, base 0xbf000000).
 * Bit 0 selects MIPS16e. Evidence: docs/research/avrcp-module-patch.md. */
typedef unsigned char u8; typedef unsigned short u16; typedef unsigned int u32;
#define FN(r,a,...) ((r(*)(__VA_ARGS__))(a|1))
#define rx_byte  FN(u8,0xbf00fd54,int,void*)
#define send_key FN(int,0xbf00ffc4,int,int) /* AVRCP key number to the player */
#define z_malloc FN(void*,0xbf015384,u32)
#define pdu_new  FN(u8*,0xbf04bd60,void*,int,int,int)
#define pdu_send FN(int,0xbf04befc,void*,u8*)
#define add_be16 FN(void,0xbf0702d8,void*,u32)
#define add_u8   FN(void,0xbf0702ac,void*,u32)
#define add_mem  FN(void,0xbf070250,void*,const void*,u32)
#define add_be32 FN(void,0xbf070310,void*,u32)
#define room     FN(u32,0xbf070204,void*)
#define old_vendor FN(void,0xbf04c2b4,void*,void*,int)
#define old_play_state FN(int,0xbf04c7ac,void*,int)
#define avctp_new FN(u8*,0xbf04bcd4,void*,int)
#define old_pass_through FN(void,0xbf04bf98,void*,void*,int)
#define old_disconnected FN(void,0xbf04bca0,void*)
#define uptime   FN(u32,0xbf076a8c,void) /* milliseconds */
#define z_free   FN(void,0xbf015394,void*)
#define uart_checksum FN(u8,0xbf00c520,int,const u8*)
#define uart_send FN(int,0xbf00c598,int,const u8*)
#define find_conn FN(u8*,0xbf066628,const u8*) /* by Bluetooth address, takes a reference */
#define release_conn FN(void,0xbf067214,u8*)
#define accept_code FN(int,0xbf066318,u8*)
#define reject_code FN(int,0xbf0662d8,u8*)
/* Zephyr's bt_conn_auth_cb. Stock leaves it empty, which tells receivers that the player can neither show nor ask. */
#define PAIRING_CALLBACKS (*(const void *volatile *)0xbfc28f08)
#define get_device FN(u32*,0xbf073cdc,const char*)
/* The firmware panics when its heap runs out, so allocate only while a spare 2 KiB page is left. */
#define FREE_PAGES (*(volatile u8 *)0xbfc2923c)
#define try_malloc(size) (FREE_PAGES < 2 ? 0 : z_malloc(size))
static inline u32 be32(const u8 *p) { return (u32)p[0] << 24 | p[1] << 16 | p[2] << 8 | p[3]; }
