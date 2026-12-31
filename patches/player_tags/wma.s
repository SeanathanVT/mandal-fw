@ Reads the album artist of WMA files, for playlist.ap only. player_patch.py puts the name of the disc number behind it.
@ player_patch.py defines READER and SHIFT, as in formats.s, and WMA, the address of the parser's bank.
	.syntax unified
	.cpu cortex-m3
	.thumb

	.equ HERE, WMA + 0x5c0
	.equ READ, owner + READER + SHIFT + 0x11a - HERE	@ r0: buffer, r1: size
	.equ SEEK, owner + READER + SHIFT + 0x1d6 - HERE	@ r0: distance, r1: 0
	.equ LINE, READER + 0x53c
	.equ FIELDS, READER + 0x590	@ as in formats.s
	.equ TRACK_TEXT, 4 * 5
	.equ SPARE_SIZE, 0x18 + 4
	.equ OWNER, 26			@ before the track text, as in guard.s
	.equ OWNER_TEXT, 22		@ bytes, without the byte-order mark and the end
	.equ NAME_SIZE, 28		@ without an end mark

	.text
@ Replaces the call of SEEK that skips the text of an unknown name. r0: size of the text, r6: size of the name, r8: 0 for a text.
@ The type and the size of the text have replaced the first two letters of the name in LINE.
owner:
	push	{r4, r5, r6, lr}
	mov	r4, r0
	bic	r1, r6, #2
	cmp	r1, #NAME_SIZE
	it	eq
	cmpeq	r8, #0
	bne	2f
	ldr	r1, =LINE + 4
	adr	r2, name
1:	ldrh	r5, [r1], #2
	ldrb	r3, [r2], #1
	cbz	r3, 3f
	cmp	r3, r5
	beq	1b
	b	2f
3:
	ldr	r1, =FIELDS
	ldr	r1, [r1]
	ldrb	r3, [r1, #SPARE_SIZE]
	cbz	r3, 2f			@ the audiobook scan
	ldr	r5, [r1, #TRACK_TEXT]
	subs	r5, #OWNER
	movw	r1, #0xfeff
	strh	r1, [r5], #2
	bic	r1, r4, #1
	cmp	r1, #OWNER_TEXT
	it	hi
	movhi	r1, #OWNER_TEXT
	movs	r3, #0
	strh	r3, [r5, r1]
	cbz	r1, 2f
	subs	r4, r1
	mov	r0, r5
	bl	READ
2:	mov	r0, r4
	movs	r1, #0
	pop	{r4, r5, r6, lr}
	b	SEEK
	.pool
name:	.asciz	"/AlbumArtist"
	.balign	4
