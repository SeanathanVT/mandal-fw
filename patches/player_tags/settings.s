@ For music.ap and setting.ap, when they have loaded their copy of the stored settings.
@ r0: that copy. Tells the other apps where it is, as the stock code does, and takes over a receiver's choice.
	.syntax unified
	.cpu cortex-m3
	.thumb

	.equ APP_SETTINGS, 0x202f88
	.equ LINK, 0x202fbc
	.equ SHUFFLE, 0x20093b		@ of the playback engine, with repeat behind it. See mengine.s
	.equ CHOSEN, 0x200a8f

	.section .p180216c8, "ax"
	.balign	4
	ldr	r1, =APP_SETTINGS
	str	r0, [r1]
	ldrb	r1, [r1, #LINK - APP_SETTINGS]
	cmp	r1, #1			@ the playback engine runs
	bne	1f
	ldr	r1, =SHUFFLE
	ldrb	r2, [r1, #CHOSEN - SHUFFLE]
	cmp	r2, #1
	bne	1f
	ldrb	r2, [r1]
	strb	r2, [r0, #0x2e]
	ldrb	r2, [r1, #1]
	strb	r2, [r0, #0x2d]
1:	bx	lr
	.pool
