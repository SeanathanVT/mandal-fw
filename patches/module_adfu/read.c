/* RAM program for the module's recovery mode: copies one piece of flash to RAM, then returns to the boot ROM.
 * tools/module_adfu.py fills in the request and runs this once per piece.
 * Evidence for the addresses: docs/research/module-recovery.md. */
typedef unsigned char u8; typedef unsigned int u32;

#define ROM_FUNCTIONS (**(u32 ***)0xc00a0120)
#define FLASH_SIZE 0x200000
#define DONE 0x4b4f4e4d

struct request { u32 address, length, done; u8 data[4096]; };
#define request ((volatile struct request *)0xbfc39000)

static void no_hook(void *flash) { (void)flash; }

void read_flash(void)
{
	u32 flash[20], *bus, *operations, i;
	u32 address = request->address, length = request->length;

	if (length > sizeof request->data || address > FLASH_SIZE - length) return;
	/* The firmware's own flash settings (0xbfc243e0), in the one-wire mode it starts with (0xbf018ffa). */
	for (i = 0; i < 20; i++) flash[i] = 0;
	flash[0] = 0xc0110000;
	flash[2] = 0x08010000;
	flash[3] = 0x5a;
	operations = ((u32 *(*)(void))ROM_FUNCTIONS[21])();
	bus = ((u32 *(*)(void))ROM_FUNCTIONS[22])();
	flash[5] = (u32)bus;
	flash[8] = bus[4];
	flash[10] = flash[11] = (u32)no_hook;
	flash[14] = (u32)operations;
	((int (*)(u32 *, u32, u8 *, u32))operations[5])(flash, address, (u8 *)request->data, length);
	request->done = DONE;
}
