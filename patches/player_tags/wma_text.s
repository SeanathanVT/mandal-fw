@ Reads the texts and the track number of a WMA file. Stock takes every character of a track text for a digit, so "3/12" becomes
@ 2912, and has room for only half of a long ASCII text.
@ One source for the four copies of the parser. The offsets are those of its bank, and only the two parts below replace stock code.
@ player_patch.py defines READER and SHIFT, as in formats.s, and WMA, the address of the parser's bank.
	.syntax unified
	.cpu cortex-m3
	.thumb

	.equ READ, bank + READER + SHIFT + 0x11a - WMA	@ r0: buffer, r1: size
	.equ SEEK, bank + READER + SHIFT + 0x1d6 - WMA	@ r0: distance, r1: 0
	.equ TEXT, bank + 0xe0004	@ in text.s
	.equ UTF16, 1			@ as in text.s
	.equ NEXT, bank + 0x2a6
	.equ LINE, READER + 0x53c
	.equ TARGET, READER + 0x58c	@ as in id3.s
	.equ FIELDS, READER + 0x590	@ as in formats.s
	.equ SIZES, 0x18
	.equ TRACK_NUMBER, 0x22

	.text
bank:
@ The track. r4: size of the value, at least 4, r8: 0 for a text
	.org	0x16a
	cmp	r8, #0
	beq	text
	ldr	r0, =LINE
	movs	r1, #4
	bl	READ
	ldr	r0, =LINE
	ldrh	r0, [r0]
	ldr	r1, =FIELDS
	ldr	r1, [r1]
	strh	r0, [r1, #TRACK_NUMBER]
	subs	r4, #4
	b	skip
	.pool

@ Every other value.
	.org	0x23c
	cmp	r8, #0
	bne	skip
text:
	ldr	r0, =TARGET
	ldr	r0, [r0]
	mov	r1, r4
	movs	r2, #UTF16
	bl	TEXT
	mov	r4, r0
skip:
	mov	r0, r4
	movs	r1, #0
	bl	SEEK
	b	NEXT
	.pool

@ Title and artist. Their sizes come first, then those of three other texts.
	.org	0x2cc
	push	{r2, r3, r4, r5, r6, lr}
	mov	r0, sp
	movs	r1, #4
	bl	READ
	movs	r0, #6
	movs	r1, #0
	bl	SEEK
	ldr	r4, [sp]
	ldr	r5, =FIELDS
	ldr	r5, [r5]
	movs	r6, #0
1:	adds	r0, r5, r6
	ldrb	r0, [r0, #SIZES]
	ldr	r1, [r5, r6, lsl #2]
	strd	r0, r1, [sp]
	mov	r0, sp
	uxth	r1, r4
	movs	r2, #UTF16
	bl	TEXT
	movs	r1, #0
	bl	SEEK
	lsrs	r4, r4, #16
	adds	r6, #1
	cmp	r6, #2
	bne	1b
	movs	r0, #1
	pop	{r2, r3, r4, r5, r6, pc}
	.pool
