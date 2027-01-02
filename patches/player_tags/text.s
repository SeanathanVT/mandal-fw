@ Tag reader, in all four apps: stores the text of a tag, for every parser. Text takes one byte for each letter, as in a Latin-1 tag, if
@ the code page of the menu language has the same letters there. Other text becomes UTF-16 with a byte-order mark. Stock has room for half as many letters in some formats as in others.
@ One source for the four copies. It replaces the whole bank of the stock UTF-8 converter.
@ player_patch.py defines READER and SHIFT, as in formats.s, TEXT, the address of this bank, SAVED, 16 bytes at the end of guard.s,
@ and CONVERT, the app's entry to the system call for code pages.
	.syntax unified
	.cpu cortex-m3
	.thumb

	.equ READ, entries + READER + SHIFT + 0x11a - TEXT	@ r0: buffer, r1: size
	.equ FINISH, entries + READER + 0x202c0 - TEXT	@ r0: fields, r1: file kind. Names missing texts
	.equ GENRE_NAME, entries + 0x1da16500 - 0x1db36500	@ r0: fields, r1: number of the genre
	.equ LINE, READER + 0x53c	@ 64 bytes, and one that is always 0
	.equ LINE_SIZE, 64
	.equ POSITION, READER + 0x588
	.if SHIFT
	.equ FILE_SIZE, SAVED - 20	@ in the state of guard.s
	.else
	.equ FILE_SIZE, SAVED - 8
	.endif
	.equ SPARE_SIZE, 0x18 + 4	@ as in formats.s
	.equ AAC, 1
	.equ M4A, 2			@ in the library scan. Audiobooks have the same number
	.equ GENRE, 4 * 3		@ from the fields, as in formats.s
	.equ GENRE_SIZE, 0x18 + 3
	.equ LAST_GENRE, 147
	@ Flags from the caller. Bits 8 to 15: start of the text in LINE, bits 16 to 23: its end there. Both are 0 for a text not read yet
	.equ UTF16, 1			@ little-endian without a byte-order mark. Without this flag: UTF-8
	.equ BIG_ENDIAN, 2
	.equ UNSYNCHRONISED, 4		@ a zero was added after each byte ff
	.equ UNCOUNTED, 8		@ the size does not count these zeros. The text is then read to its end
	.equ PAGES, 0x10		@ a function of the caller reads the text
	.equ READ_MORE, 8		@ its address, in the caller's structure
	@ Flags of this code
	.equ WIDE, 0x20			@ the field holds UTF-16
	.equ AFTER_FF, 0x40
	.equ HIGH_SURROGATE, 0xd800 >> 10
	.equ FROM_CODE_PAGE, 0x1b	@ r0: UTF-16 with an end, r1: text, r2: its size
	.equ NEXT, 'A' << 8		@ a letter behind the one to convert

	.text
entries:
	b.w	consumed
	b.w	text
	b.w	genre

@ For the M4A parser, in place of the stock function. Returns the number of bytes read.
consumed:
	push	{r1, lr}
	bl	text
	pop	{r1, lr}
	subs	r0, r1, r0
	bx	lr

@ r0: {size, address} of the field, r1: size of the text, without the part in LINE, r2: flags. Returns the bytes not read.
@ r4: field, r5: bytes not read, r6: size of the field, r7: letters stored, r8: flags, r9 and sl: start and end of the bytes in LINE,
@ r11: the caller's structure, or the first byte of a letter in UTF-16. No caller needs it back.
text:
	push	{r8, r9, sl, lr}
	ldr	r3, =SAVED		@ stock has little stack left
	stmia	r3, {r4, r5, r6, r7}
	mov	fp, r0
	ldrb	r6, [r0]
	ldr	r4, [r0, #4]
	mov	r5, r1
	mov	r8, r2
	ldr	r0, =LINE
	ubfx	r1, r2, #8, #8
	add	r9, r0, r1
	add	sl, r0, r2, lsr #16
	movs	r7, #0
	cmp	r6, #0
	beq	end
	strb	r7, [r4]
next:
	tst	r8, #UTF16
	bne	utf16
	movs	r0, #4			@ the longest letter
	bl	fill
	cmp	r9, sl
	beq	end
	ldrb	r0, [r9], #1
	cmp	r0, #0
	beq	end
	movs	r3, #0			@ the second half of a letter with two units
	mvn	r1, r0
	lsls	r1, #24
	clz	r1, r1			@ bytes of the letter, or 0 for ASCII
	subs	r1, #2
	cmp	r1, #2
	bhi	store
	movs	r2, #0x1f
	lsrs	r2, r1
	ands	r2, r0
	mov	ip, r9
1:	ldrb	lr, [ip], #1		@ a zero follows the last byte
	cmp	lr, #0
	beq	end			@ a cut letter
	eor	lr, #0x80
	cmp	lr, #0x3f
	bhi	store			@ not UTF-8: take the byte for a letter of Latin-1
	orr	r2, lr, r2, lsl #6
	subs	r1, #1
	bpl	1b
	mov	r9, ip
	mov	r0, r2
	subs	r2, #0x10000
	blo	store
	ubfx	r3, r0, #0, #10
	orr	r3, #0xdc00
	ubfx	r0, r2, #10, #10
	orr	r0, #0xd800
	b	store

utf16:
	bl	byte
	mov	fp, r0
	bl	byte
	orr	r0, fp, r0, lsl #8
	movs	r3, #0
	tst	r8, #BIG_ENDIAN
	it	ne
	rev16ne	r0, r0
	cmp	r0, #0
	beq	end
	movw	r1, #0xfffe		@ the byte-order mark the other way round
	cmp	r0, r1
	bne	store
	eor	r8, #BIG_ENDIAN
	b	next

@ r0: a unit of UTF-16, r3: the one after it, or 0
store:
	movw	r1, #0xfeff
	cmp	r0, r1
	beq	next
	cbnz	r7, 1f
	cmp	r0, #' '		@ not in front of the text, where it takes room
	beq	next
1:	lsrs	r2, r6, #1
	subs	r2, #2			@ letters of UTF-16 in the field
	tst	r8, #WIDE
	bne	3f
	cmp	r0, #0x80
	blo	5f
	adr	ip, windows
	sub	r1, r0, #0x80
	cmp	r1, #0x20
	it	lo			@ a program took such a byte for Latin-1
	ldrhlo	r0, [ip, r1, lsl #1]
	mov	r1, r0			@ its byte, if it has one
	sub	lr, r0, #0xa0
	cmp	lr, #0x60
	blo	7f
	movs	r1, #0x80
6:	ldrh	lr, [ip], #2
	cmp	lr, r0
	beq	7f
	adds	r1, #1
	cmp	r1, #0xa0
	blo	6b
	b	1f
7:	orr	r1, #NEXT		@ in Chinese, Japanese and Korean, the system takes two bytes for one letter
	push	{r0, r1, r2, r3}
	add	r1, sp, #4
	add	r0, sp, #8
	movs	r2, #2
	movs	r3, #FROM_CODE_PAGE
	bl	convert
	pop	{r0, r1, r2, r3}
	movs	r3, #0			@ overwritten, and only UTF-16 has a second unit
	orr	ip, r0, #NEXT << 8
	cmp	r2, ip
	lsr	r2, r6, #1
	sub	r2, #2
	bne	1f
	mov	r0, r1
5:	adds	r1, r7, #1
	cmp	r1, r6
	bhs	end
	strb	r0, [r4, r7]
	mov	r7, r1
	movs	r1, #0			@ always with an end, because a cut file ends the parser in READ
	strb	r1, [r4, r7]
	b	next
1:	cmp	r7, r2
	bge	end
	movs	r1, #0
	add	ip, r4, r7, lsl #1
	strh	r1, [ip, #2]
	mov	r1, r7
2:	subs	r1, #1
	blo	4f
	ldrb	lr, [r4, r1]
	sub	ip, lr, #0x80
	cmp	ip, #0x20
	bhs	6f
	adr	lr, windows
	ldrh	lr, [lr, ip, lsl #1]
6:	add	ip, r4, r1, lsl #1
	strh	lr, [ip, #2]
	b	2b
4:	movw	r1, #0xfeff
	strh	r1, [r4]
	orr	r8, #WIDE
3:	lsrs	r1, r0, #10
	cmp	r1, #HIGH_SURROGATE	@ never store only half of a letter
	it	eq
	subeq	r2, #1
	cmp	r7, r2
	bge	end
	adds	r7, #1
	movs	r1, #0
	add	ip, r4, r7, lsl #1
	strh	r1, [ip, #2]
	strh	r0, [ip]
	mov	r0, r3
	movs	r3, #0
	cmp	r0, #0
	bne	store
	b	next

end:
	tst	r8, #UNCOUNTED
	beq	2f
1:	cmp	r9, sl
	it	eq
	cmpeq	r5, #0
	beq	2f
	bl	byte
	b	1b
2:	mov	r0, r5
	ldr	r3, =SAVED
	ldmia	r3, {r4, r5, r6, r7}
	pop	{r8, r9, sl, pc}

@ The letters of the bytes 80 to 9f in the Windows code page, which programs also write to Latin-1 tags
	.balign	4
windows:
	.hword	0x20ac, 0x81, 0x201a, 0x192, 0x201e, 0x2026, 0x2020, 0x2021, 0x2c6, 0x2030, 0x160, 0x2039, 0x152, 0x8d, 0x17d, 0x8f
	.hword	0x90, 0x2018, 0x2019, 0x201c, 0x201d, 0x2022, 0x2013, 0x2014, 0x2dc, 0x2122, 0x161, 0x203a, 0x153, 0x9d, 0x17e, 0x178

convert:
	movw	ip, #:lower16:CONVERT
	movt	ip, #:upper16:CONVERT
	bx	ip

@ Returns the next byte of the text, or 0 at its end.
byte:
	push	{lr}
1:	movs	r0, #1
	bl	fill
	movs	r0, #0
	cmp	r9, sl
	beq	3f
	ldrb	r0, [r9], #1
	cbnz	r0, 2f
	tst	r8, #AFTER_FF
	beq	3f
	bic	r8, #AFTER_FF		@ this zero was added
	tst	r8, #UNCOUNTED
	it	ne
	addne	r5, #1
	b	1b
2:	bic	r8, #AFTER_FF
	cmp	r0, #0xff
	bne	3f
	tst	r8, #UNSYNCHRONISED
	it	ne
	orrne	r8, #AFTER_FF
3:	pop	{pc}

@ Read on if LINE holds less than r0 bytes.
fill:
	sub	r1, sl, r9
	cmp	r1, r0
	bhs	3f
	cbz	r5, 3f
	push	{lr}
	ldr	r0, =LINE
	mov	r2, r9
	mov	r9, r0
1:	subs	r1, #1			@ the first bytes of a letter
	ittt	hs
	ldrbhs	r3, [r2], #1
	strbhs	r3, [r0], #1
	bhs	1b
	ldr	r1, =LINE + LINE_SIZE
	subs	r1, r0
	cmp	r1, r5
	it	hi
	movhi	r1, r5
	ldr	r2, =POSITION		@ past the end of a cut file, READ repeats old bytes
	ldr	r2, [r2]
	ldr	r3, =FILE_SIZE
	ldr	r3, [r3]
	subs	r3, r2
	cmp	r1, r3
	it	hi
	movhi	r1, r3
	subs	r5, r1
	add	sl, r0, r1
	tst	r8, #PAGES
	beq	2f
	ldr	r3, [fp, #READ_MORE]
	blx	r3
	b	4f
2:	bl	READ
4:	movs	r0, #0
	strb	r0, [sl]
	pop	{pc}
3:	bx	lr

@ A genre can be a number, such as "17" or "(17)". Runs for every format when its parser is done. r0: fields, r1: file kind
genre:
	.if SHIFT
	ldrb	r2, [r0, #SPARE_SIZE]
	cbz	r2, 1f			@ the audiobook scan
	cmp	r1, #M4A
	it	eq
	moveq	r1, #AAC		@ a song without an artist is not by "Unknown Author"
1:
	.endif
	push	{r0, r1, r4, lr}
	ldrb	r1, [r0, #GENRE_SIZE]
	cbz	r1, 4f
	ldr	r2, [r0, #GENRE]
	movs	r4, #-'0' & 0xff	@ what has to follow the number, less '0'
	ldrb	r3, [r2]
	cmp	r3, #'('
	itt	eq
	addeq	r2, #1
	moveq	r4, #(')' - '0') & 0xff
	mov	ip, r2
	movs	r1, #0
1:	ldrb	r3, [r2], #1
	subs	r3, #'0'
	cmp	r3, #9
	bhi	2f
	add	r1, r1, r1, lsl #2
	add	r1, r3, r1, lsl #1
	cmp	r1, #LAST_GENRE
	bls	1b
	b	4f
2:	uxtb	r3, r3
	cmp	r3, r4
	bne	4f
	subs	r2, #1
	cmp	r2, ip
	beq	4f			@ no digit
	bl	GENRE_NAME
4:	pop	{r0, r1, r4, lr}
	b.w	FINISH
	.pool
