@ Reads the track number of a WMA file. Stock takes every character of its text for a digit, so "3/12" becomes 2912.
@ One source for the four copies of the parser. It replaces the stock code at 0x16c in the parser's bank.
@ player_patch.py defines READER and SHIFT, as in formats.s, and WMA, the address of the parser's bank.
	.syntax unified
	.cpu cortex-m3
	.thumb

	.equ HERE, WMA + 0x16c
	.equ READ, track + READER + SHIFT + 0x11a - HERE	@ r0: buffer, r1: size
	.equ SEEK, track + READER + SHIFT + 0x1d6 - HERE	@ r0: distance, r1: 0
	.equ NEXT, track + 0x2a6 - 0x16c
	.equ LINE, READER + 0x53c
	.equ TARGET, READER + 0x58c	@ points to the size of the field and, after four bytes, its address
	.equ FIELDS, READER + 0x590	@ as in formats.s
	.equ TRACK_NUMBER, 0x22

	.text
@ r4: size of the value, at least 4, r8: 0 for a text. A text goes to the field, in UTF-16 like those of the other parsers.
track:
	mov	r9, #0			@ the number, if it is not a text
	ldr	r6, =TARGET
	ldr	r6, [r6]
	ldrb	r5, [r6]
	cmp	r8, #0
	bne	1f
	subs	r5, #4			@ the byte-order mark and the end
	it	lo
	movlo	r5, #0
	cbz	r5, 2f
	cmp	r5, r4
	it	hi
	movhi	r5, r4
	bic	r5, #1
	ldr	r6, [r6, #4]
	movw	r0, #0xfeff
	strh	r0, [r6], #2
	movs	r0, #0
	strh	r0, [r6, r5]
	mov	r0, r6
	mov	r1, r5
	bl	READ
	b	2f
1:	movs	r5, #4
	ldr	r0, =LINE
	mov	r1, r5
	bl	READ
	ldr	r0, =LINE
	ldrh	r9, [r0]
2:	subs	r0, r4, r5
	movs	r1, #0
	bl	SEEK
	ldr	r0, =FIELDS
	ldr	r0, [r0]
	strh	r9, [r0, #TRACK_NUMBER]
	b	NEXT
	.pool
