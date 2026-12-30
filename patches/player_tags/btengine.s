@ A receiver reports its volume, in btengine.ap.
@ The section is named after the address it replaces.
	.syntax unified
	.cpu cortex-m3
	.thumb

@ A receiver whose first report is zero gets the player's level. Stock kept waiting for a zero after other levels,
@ so a receiver that was turned down to zero was turned up again.
	.section .p0010f314, "ax"
	.balign	4
report:
	strb	r5, [r0, #4]
	ldr	r1, report + 0x16c	@ =1 until the first report
	ldrb	r0, [r1]
	movs	r2, #0
	strb	r2, [r1]
	cbz	r0, report + 0x20	@ unchanged: takes over the receiver's level
	cbnz	r5, report + 0x20
	movs	r0, #8			@ send the player's level
	ldr	r1, report + 0x168	@ =pointer to the volume event
	ldr	r1, [r1]
	strb	r0, [r1]
	b	report + 0x38
