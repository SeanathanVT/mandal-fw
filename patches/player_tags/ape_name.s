@ Compares whole names of APE items, and reads the album artist in playlist.ap. Stock takes "Album Artist" for "Album".
@ One source for the four copies of the parser, at the end of its bank.
@ player_patch.py defines READER and SHIFT, as in formats.s, and APE, the address of the parser's bank.
	.syntax unified
	.cpu cortex-m3
	.thumb

	.equ HERE, APE + 0x480 + 0x78
	.equ READ, name + READER + SHIFT + 0x11a - HERE	@ r0: buffer, r1: size
	.equ FIND_NAME, name + 0x16e - 0x480 - 0x78	@ r0: LINE. Returns the number of the field, or -1
	.equ WAV, 8			@ as in formats.s
	.equ WANTED, name + 0x3fc - 0x480 - 0x78	@ stock pointers: to a byte for each field, zero once it was found
	.equ NAME_SIZES, name + 0x400 - 0x480 - 0x78
	.equ ITEM_SIZE, name + 0x414 - 0x480 - 0x78
	.equ FIELDS, READER + 0x590	@ as in formats.s
	.equ TRACK_TEXT, 4 * 5
	.equ SPARE_SIZE, 0x18 + 4
	.equ OWNER, 26			@ before the track text, as in guard.s

	.text
	.balign	4
@ For formats.s, whose bank is full. r2: a text, r9: the file kind. In a WAV file, the text can have another encoding: a cut letter alone does not count.
@ Returns r1: its length, or 0 if it is not UTF-8 or only ASCII. Keeps r0 and r2.
utf8_length:
	push	{r0, r4, lr}
	mov	r1, r2
	ldr	r3, [r2]
	lsls	r3, r3, #8
	ldr	r4, =0xef << 8 | 0xbb << 16 | 0xbf << 24
	cmp	r3, r4
	bne	7f
6:	ldrb	r3, [r1, #3]		@ drop the byte-order mark
	strb	r3, [r1], #1
	cmp	r3, #0
	bne	6b
	mov	r1, r2
7:	movs	r3, #0			@ bytes left in the letter
	movs	r4, #0
	cmp	r9, #WAV
	it	lo
	movlo	r4, #1
	mov	ip, #0
1:	ldrb	r0, [r1], #1
	cbz	r0, 4f
	cbz	r3, 2f
	bic	r0, #0x3f
	cmp	r0, #0x80
	bne	5f
	subs	r3, #1
	bne	1b
	movs	r4, #1			@ a whole letter
	b	1b
2:	cmp	r0, #0x80
	blo	1b
	mov	ip, #1
	sub	r3, r0, #0xc2
	cmp	r3, #0xf4 - 0xc2
	bhi	5f
	movs	r3, #1
	cmp	r0, #0xe0
	it	hs
	addhs	r3, #1
	cmp	r0, #0xf0
	it	hs
	addhs	r3, #1
	b	1b
4:	ands	ip, r4
	beq	5f
	subs	r1, r1, r2
	subs	r1, #1
	pop	{r0, r4, pc}
5:	movs	r1, #0
	pop	{r0, r4, pc}
	.pool
	.org	0x78
@ Replaces the call of FIND_NAME, which finds "Album" in every name that starts with it.
name:
	push	{r4, r5, r6, lr}
	mov	r4, r0
	.if SHIFT
	b	owner
	.endif
find:
	mov	r0, r4
	bl	FIND_NAME
	adds	r1, r0, #1
	beq	1f
	ldr	r1, NAME_SIZES
	ldrb	r1, [r1, r0]
	ldrb	r1, [r4, r1]
	cbz	r1, 1f
	cmp	r1, #'N'		@ "TrackNumber" and "DiscNumber" are in use, too
	beq	1f
	ldr	r1, WANTED
	movs	r2, #1
	strb	r2, [r1, r0]
	mov	r0, #-1
1:	pop	{r4, r5, r6, pc}

	.if SHIFT
@ The album artist counts as an unknown field, whose rest the caller skips.
owner:
	ldrd	r2, r3, [r4]
	ldr	r1, ='A' | 'L' << 8 | 'B' << 16 | 'U' << 24
	cmp	r2, r1
	bne	3f
	ldrd	r5, r6, [r4, #8]
	ldr	r1, ='M' | 'A' << 8 | 'R' << 16 | 'T' << 24
	cmp	r3, r1
	bne	1f
	ldr	r1, ='I' | 'S' << 8 | 'T' << 16
	cmp	r5, r1
	b	2f
1:	ldr	r1, ='M' | ' ' << 8 | 'A' << 16 | 'R' << 24
	cmp	r3, r1
	ldr	r1, ='T' | 'I' << 8 | 'S' << 16 | 'T' << 24
	it	eq
	cmpeq	r5, r1
	it	eq
	tsteq	r6, #0xff
2:	bne	3f
	ldr	r1, =FIELDS
	ldr	r1, [r1]
	ldrb	r0, [r1, #SPARE_SIZE]
	cbz	r0, 3f			@ the audiobook scan
	ldr	r0, [r1, #TRACK_TEXT]
	subs	r0, #OWNER
	ldr	r2, ITEM_SIZE
	ldr	r3, [r2]
	mov	r1, r3
	cmp	r1, #OWNER - 1
	it	hi
	movhi	r1, #OWNER - 1
	subs	r3, r1
	str	r3, [r2]
	movs	r3, #0
	strb	r3, [r0, r1]
	cbz	r1, 3f
	bl	READ
	mov	r0, #-1
	pop	{r4, r5, r6, pc}
3:	b	find
	.pool
	.endif
