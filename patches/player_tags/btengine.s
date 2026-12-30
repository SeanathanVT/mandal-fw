@ The Bluetooth engine: a receiver's volume, and the pairing code and its answer. In btengine.ap.
@ Each section is named after the address it replaces.
	.syntax unified
	.cpu cortex-m3
	.thumb

@ A receiver whose first report is zero gets the player's level. Stock kept waiting for a zero after other levels,
@ so a receiver that was turned down to zero was turned up again.
	.section .p0010f314, "ax"
	.balign	4
report:					@ r0: the volume event, r5: the receiver's volume
	strb	r5, [r0, #4]
	ldr	r1, report + 0x16c	@ =1 until the first report
	ldrb	r2, [r1]
	movs	r3, #0
	strb	r3, [r1]
	cbz	r2, report + 0x20	@ unchanged: takes over the receiver's level
	cbnz	r5, report + 0x20
	movs	r3, #8			@ send the player's level
	strb	r3, [r0]
	b	report + 0x38

@ Module command 0x27, which stock drops: a pairing code for bt.s, with the top bit set. r4: 0x10e5a2, the packet
	ldr.w	r0, [r4, #10]
	str.w	r0, [r4, #0x10e54c - 0x10e5a2]
	b	report + 0x10f46a - 0x10f314

@ Sends one byte to the module and waits for its answer: stock's command 6, and command 0x31 with the sub-ID 0x10.
	.section .p1e88fa00, "ax"
	.balign	4
command_6:				@ r0: byte
	push	{r4, r5, r6, r7, lr}
	movs	r6, #6
	movs	r7, #5
	b	1f
command_31:				@ r0: byte
	push	{r4, r5, r6, r7, lr}
	movs	r6, #0x31
	movs	r7, #6
1:	mov	r5, r0
	bl	command_6 + 0x1e88fefc - 0x1e88fa00	@ clears the packet
	ldr	r4, packet
	subs	r0, r7, #3
	strb	r0, [r4, #2]
	strb	r6, [r4, #3]
	strb	r6, [r4, #0x10]		@ the command to wait for
	movs	r0, #0x10
	strb	r0, [r4, #4]
	subs	r2, r7, #1
	strb	r5, [r4, r2]
	movs	r1, #0
2:	ldrb	r0, [r4, r2]
	subs	r1, r1, r0
	subs	r2, #1
	bne	2b
	strb	r1, [r4, r7]
	adds	r1, r7, #1
	mov	r0, r4
	bl	command_6 + 0x1e88ff06 - 0x1e88fa00
	bl	command_6 + 0x1e88ff10 - 0x1e88fa00
	pop	{r4, r5, r6, r7, pc}
	.balign	4
packet:	.word	0x10e5da

	.section .p1e8efb96, "ax"
	.balign	4
wrapper:				@ stock, except that it shares the end of the one in front of it
	push	{r4, r5, r6, lr}
	mov	r4, r0
	bl	wrapper + 0x1e84fdf0 - 0x1e8efb96
	b	wrapper + 0x1e8efb88 - 0x1e8efb96
@ Message 0x331a of bt.s. r4: message, r5: 0
	ldrb	r0, [r4, #4]
	bl	wrapper + 0x1e88fa08 - 0x1e8efb96	@ command_31
	b	wrapper + 0x1e8efb8a - 0x1e8efb96
