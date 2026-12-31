@ Forms of ID3v2.3 and v2.4 tags that the stock parser drops: big-endian and unsynchronised UTF-16, the extended header of v2.4,
@ and frames of v2.4 that start with a length or a group.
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
	.equ TARGET, READER + 0x58c	@ points to the size of the field and, after four bytes, its address
	.equ TAG_FLAGS, 5
	.equ FRAME_FLAGS, 9
	.equ ENCODING, 10
	.equ FIRST, 12			@ free after the header, and saves stack: stock has little left
	.equ NEXT, 13
	.equ UTF16_BE, 2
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
	ldrb	r0, [r4, #FRAME_FLAGS]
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
	and	r1, r0, #0x7f		@ 7 bits in each byte
	ubfx	r2, r0, #8, #7
	orr	r1, r1, r2, lsl #7
	ubfx	r2, r0, #16, #7
	orr	r1, r1, r2, lsl #14
	ubfx	r2, r0, #24, #7
	orr	r0, r1, r2, lsl #21
	bx	lr
1:	bic	r0, #0x80000000		@ the parser compares sizes as signed numbers
	bx	lr

@ Read a UTF-16 text and go to the end of the frame. r4: LINE, r5: bytes left in the frame, sl: version
@ r6: destination, r7: room, r8: whether the text is big-endian, r9: the byte before
	.org	0xb8
utf16:
	push	{r8, r9, lr}
	ldr	r0, =TARGET
	ldr	r0, [r0]
	ldrb	r7, [r0]
	ldr	r6, [r0, #4]
	bic	r7, #1
	subs	r7, #4			@ the byte order mark and the end
	mov	r9, #0
	ldrb	r8, [r4, #ENCODING]
	subs	r8, #UTF16_BE - 1
	bne	1f
	bl	unit
	movw	r1, #0xfeff
	cmp	r0, r1
	beq	1f
	mov	r8, #1
	movw	r1, #0xfffe
	cmp	r0, r1
	bne	3f			@ without a mark, the text stays empty
1:	movw	r0, #0xfeff
	strh	r0, [r6], #2
2:	movs	r0, #0			@ here, because a cut file ends the parser in READ
	strh	r0, [r6]
	cmp	r7, #0
	ble	3f
	bl	unit
	cmp	r8, #0
	it	ne
	revne	r0, r0
	it	ne
	lsrne	r0, #16
	cbz	r0, 3f
	strh	r0, [r6], #2
	subs	r7, #2
	b	2b
3:	mov	r0, r5
	pop	{r8, r9, lr}
	b	skip

@ Returns the next two bytes of the text, or 0 at its end.
unit:
	push	{lr}
	bl	byte
	strb	r0, [r4, #FIRST]
	bl	byte
	ldrb	r1, [r4, #FIRST]
	orr	r0, r1, r0, lsl #8
	pop	{pc}

byte:
	push	{lr}
1:	movs	r0, #0
	cmp	r5, #0
	ble	3f
	add	r0, r4, #NEXT
	movs	r1, #1
	bl	READ
	ldrb	r0, [r4, #NEXT]
	subs	r5, #1
	cbnz	r0, 2f
	cmp	r9, #0xff
	bne	2f
	uxtb	r1, sl
	cmp	r1, #4
	ldrb	r1, [r4, #FRAME_FLAGS]
	it	ne
	movne	r1, #0
	lsls	r1, #30			@ in v2.4, the frame can also say it
	it	pl
	tstpl	sl, #UNSYNCHRONISED
	beq	2f
	mov	r9, #0			@ the zero after ff was added, and only v2.4 counts it
	uxtb	r1, sl
	cmp	r1, #4
	it	ne
	addne	r5, #1
	b	1b
2:	mov	r9, r0
3:	pop	{pc}

@ Replaces the calls of SEEK. r0: distance, which does not count the added zeros in v2.3
	.org	0x180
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
	.pool
