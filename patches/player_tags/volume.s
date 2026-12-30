@ The volume buttons and the volume slider, in the apps that a player image replaces.
@ A receiver's report changes the live level only. Stock continues from the stored one, so the receiver jumps back to it.
@ START is the address that this replaces, SET_VOLUME that of the function that sends the level to the engine and the receiver.
	.syntax unified
	.cpu cortex-m3
	.thumb

	.equ LIVE, 0x202fc3 - 0x202f88

	.balign	4
button:					@ r0: 1 for up
	push	{r4, lr}
	mov	r4, r0
	bl	take_over
	cmp	r4, #1
	bne	1f
	cmp	r0, r2
	bge	2f
	adds	r0, #1
	b	2f
1:	cbz	r0, 2f
	subs	r0, #1
2:	strb	r0, [r1, #0x11]
	bl	button + SET_VOLUME - START
	pop	{r4, pc}

@ Stores the live level, at most the user's limit. Returns r0: level, r1: settings, r2: limit.
take_over:
	ldr	r3, button + 0x34	@ =0x202f88, pointer to the open app's settings
	ldr	r1, [r3]
	ldrb	r0, [r3, #LIVE]
	ldrb	r2, [r1, #0x10]
	cmp	r0, r2
	it	gt
	movgt	r0, r2
	strb	r0, [r1, #0x11]
	bx	lr
