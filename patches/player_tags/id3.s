@ Forms of ID3v2.3 and v2.4 tags that the stock parser drops: UTF-16 that is big-endian, unsynchronised or without a byte-order mark,
@ the extended header of v2.4, and frames of v2.4 that start with a length or a group, or have a size in the form of v2.3.
@ One source for the four copies of the parser, at the end of its bank.
@ player_patch.py defines READER and SHIFT, as in formats.s, and ID3, the address of the parser's bank.
	.syntax unified
	.cpu cortex-m3
	.thumb

	.equ HERE, ID3 + 0x53c
	.equ FRAMES, tag + 0x1ce - 0x53c	@ r0: end of the tag, r1: version
	.equ READ, tag + READER + SHIFT + 0x11a - HERE	@ r0: buffer, r1: size
	.equ SEEK, tag + READER + SHIFT + 0x1d6 - HERE	@ r0: distance, r1: 0
	.equ LINE, READER + 0x53c	@ 64 bytes. The parser reads the header of the tag and of each frame to it
	.equ POSITION, 0x588 - 0x53c	@ from LINE
	.equ TARGET, READER + 0x58c	@ points to the size of the field and, after four bytes, its address
	.equ TAG_FLAGS, 5
	.equ FRAME_FLAGS, 9
	.equ ENCODING, 10
	.equ PEEK, 4			@ the size there is no longer needed
	.equ UTF16_BE, 2
	.equ UTF8, 3
	.equ TEXT, tag + 0x1db36504 - 0x1da36500 - 0x53c	@ in text.s, with these flags
	.equ TEXT_UTF16, 1
	.equ TEXT_BIG_ENDIAN, 2
	.equ TEXT_UNSYNCHRONISED, 4
	.equ TEXT_UNCOUNTED, 8
	.equ UNSYNCHRONISED, 0x30000	@ added to the version, in sl

	.text
@ Replaces the call of FRAMES.
tag:
	push	{r4, r5, r6, lr}
	mov	r4, r0
	mov	r5, r1
	ldr	r6, =LINE
	ldrb	r0, [r6, #TAG_FLAGS]
	tst	r0, #0x80
	it	ne
	orrne	r5, #UNSYNCHRONISED
	lsls	r0, #25			@ an extended header
	bpl	1f
	mov	r0, r6
	movs	r1, #4
	bl	READ
	mov	r0, r6
	mov	r1, r5
	bl	get_size
	uxtb	r1, r5
	cmp	r1, #4
	it	eq
	subeq	r0, #4			@ only v2.4 counts the size itself
	movs	r1, #0
	bl	SEEK
1:	mov	r0, r4
	mov	r1, r5
	pop	{r4, r5, r6, lr}
	b.w	FRAMES

@ Replaces the read of a frame's header and of its first byte, the encoding of a text. r4: LINE, sl: version.
@ Returns r5: the size of the frame.
	.org	0x44
frame:
	push	{r6, lr}
	bl	READ
	adds	r0, r4, #4
	mov	r1, sl
	bl	get_size
	mov	r5, r0
	uxtb	r0, sl
	cmp	r0, #4
	bne	1f
	ldr	r6, [r4, #4]
	rev	r6, r6
	tst	r6, #0x80808080
	bne	2f
	cmp	r5, r6
	beq	2f
	mov	r0, r5			@ it can also be a size of v2.3
	bl	fits
	beq	2f
	mov	r0, r6
	bl	fits
	it	eq
	moveq	r5, r6
2:	ldrb	r0, [r4, #FRAME_FLAGS]
	ubfx	r6, r0, #6, #1		@ a group has one byte, and a length four
	lsls	r0, #31
	it	ne
	addne	r6, #4
	cbz	r6, 1f
	cmp	r5, r6
	bls	1f
	subs	r5, r6
	subs	r0, r6, #1
	movs	r1, #0
	bl	SEEK
	add	r0, r4, #ENCODING
	movs	r1, #1
	bl	READ
1:	pop	{r6, pc}

@ r0: address, r1: version
get_size:
	ldr	r0, [r0]
	rev	r0, r0
	uxtb	r1, r1
	cmp	r1, #4
	bne	1f
	tst	r0, #0x80808080		@ some programs write the sizes of v2.4 as in v2.3
	bne	1f
	and	r1, r0, #0x7f007f00	@ 7 bits in each byte
	and	r0, #0x007f007f
	orr	r0, r0, r1, lsr #1
	lsrs	r1, r0, #16
	uxth	r0, r0
	orr	r0, r0, r1, lsl #14
	bx	lr
1:	bic	r0, #0x80000000		@ the parser compares sizes as signed numbers
	bx	lr

@ Read a text that is not in Latin-1, and go to the end of the frame. r4: LINE, r5: bytes left in the frame, sl: version
	.org	0xd0
text:
	mov	r6, lr
	movs	r2, #0
	ldrb	r0, [r4, #ENCODING]
	cmp	r0, #UTF8
	beq	2f
	movs	r2, #TEXT_UTF16
	cmp	r0, #UTF16_BE
	it	eq
	moveq	r2, #TEXT_UTF16 | TEXT_BIG_ENDIAN
	uxtb	r1, sl
	tst	sl, #UNSYNCHRONISED
	beq	1f
	orr	r2, #TEXT_UNSYNCHRONISED
	cmp	r1, #4
	it	ne
	orrne	r2, #TEXT_UNCOUNTED	@ only v2.4 counts the added zeros
1:	cmp	r1, #4
	bne	2f
	ldrb	r0, [r4, #FRAME_FLAGS]
	lsls	r0, #30			@ in v2.4, the frame can also say it
	it	mi
	orrmi	r2, #TEXT_UNSYNCHRONISED
2:	ldr	r0, =TARGET
	ldr	r0, [r0]
	mov	r1, r5
	bl	TEXT
	mov	lr, r6
	b	skip

@ Replaces the calls of SEEK. r0: distance, which does not count the added zeros in v2.3
	.org	0x120
skip:
	cmp	sl, #UNSYNCHRONISED | 3
	beq	1f
	movs	r1, #0
	b.w	SEEK
1:	push	{r5, r6, r7, lr}
	mov	r5, r0
	movs	r7, #0
2:	cmp	r5, #0
	ble	5f
	mov	r6, r5
	cmp	r6, #64
	it	hi
	movhi	r6, #64
	mov	r0, r4
	mov	r1, r6
	bl	READ
	subs	r5, r6
	mov	r0, r4
3:	ldrb	r1, [r0], #1
	cbnz	r1, 4f
	cmp	r7, #0xff
	it	eq
	addeq	r5, #1
4:	mov	r7, r1
	subs	r6, #1
	bne	3b
	b	2b
5:	pop	{r5, r6, r7, pc}

@ Sets the zero flag if a frame of the size r0 ends at the name of another one, at zeros or at the end of the tag. r9: end of the tag
fits:
	push	{r5, r6, r7, lr}
	ldr	r5, [r4, #POSITION]
	subs	r1, r5, #1		@ the first byte of the frame is already read
	add	r1, r0
	cmp	r1, r9
	bhs	3f
	movs	r0, #0
	bl	SEEK
	adds	r0, r4, #PEEK
	movs	r1, #4
	bl	READ
	movs	r0, #0
	mov	r1, r5
	bl	SEEK
	ldr	r6, [r4, #PEEK]
1:	cmp	r6, #0
	beq	3f
	uxtb	r0, r6
	subs	r0, #'0'
	cmp	r0, #9
	bls	2f
	subs	r0, #'A' - '0'
	cmp	r0, #'Z' - 'A'
	bhi	3f
2:	lsrs	r6, #8
	b	1b
3:	pop	{r5, r6, r7, pc}
	.pool
