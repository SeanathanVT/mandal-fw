@ The parser of Ogg Vorbis comments, in place of the stock one. That one looks for the start of the comments without reading the
@ pages, takes the page headers inside them for text, and knows no track number.
@ player_patch.py defines READER, SHIFT (as in formats.s) and OGG, the address of this bank. In mengine.ap also TOTAL, that of total.s.
	.syntax unified
	.cpu cortex-m3
	.thumb

	.equ INIT, parse + READER + SHIFT + 0xf4 - OGG
	.equ READ, parse + READER + SHIFT + 0x11a - OGG	@ r0: buffer, r1: size
	.equ SEEK, parse + READER + SHIFT + 0x1d6 - OGG	@ r0: distance, r1: 0
	.equ CAPITALS, parse + READER + SHIFT + 0x240 - OGG	@ r0: text, r1: the character to stop at
	.equ LINE, READER + 0x53c	@ 64 bytes, and one that is always 0
	.equ WANTED, 0x57d - 0x53c	@ from LINE. One byte for each field, 1 until its text was found
	.equ FIELDS, 0x590 - 0x53c	@ from LINE, as in formats.s
	.equ SIZES, 0x18
	.equ TRACK, 5
	.equ COMMENT, 0x180417b4	@ comment in playlist.s
	.equ LINE_SIZE, 64
	.equ SEGMENTS, 26		@ in the page header: their number, then one byte with the size of each
	.equ MAX_PAGES, 8		@ before the comments

	.text
@ Returns 1 if a text was found.
@ r4: pages or comments left, r5: LINE, r6: result, r7: bytes left in the page, r8: size of the comment
parse:
	push	{r4, r5, r6, r7, r8, lr}
	bl	INIT
	ldr	r5, =LINE
	movs	r6, #0
	movs	r7, #0
	movs	r4, #MAX_PAGES
1:	mov	r0, r7
	movs	r1, #0
	bl	SEEK
	movs	r7, #0
	movs	r1, #7
	bl	read
	cbz	r0, done
	ldr	r0, [r5]
	ldr	r1, =3 | 'v' << 8 | 'o' << 16 | 'r' << 24
	cmp	r0, r1
	beq	2f
	subs	r4, #1
	bne	1b
done:
	mov	r0, r6
	pop	{r4, r5, r6, r7, r8, pc}

2:	bl	number			@ the encoder's name
	mov	r1, r0
	bl	read
	bl	number
	mov	r4, r0
next:
	subs	r4, #1
	blo	done
	bl	number
	mov	r8, r0
	mov	r1, r0
	cbnz	r4, 1f			@ skipping the last one, often a cover, would read each of its pages
	cmp	r1, #LINE_SIZE
	it	hi
	movhi	r1, #LINE_SIZE
1:	bl	read
	cmp	r0, #0
	beq	done
	cmp	r8, #LINE_SIZE
	itt	lo
	movlo	r0, #0
	strblo	r0, [r5, r8]
	.if SHIFT
	ldr	r0, [r5, #FIELDS]	@ guard.s does this too, but misses a name that is divided between two pages
	ldrb	r1, [r0, #SIZES + 4]
	cbz	r1, 1f
	ldr	r0, [r0, #TRACK * 4]
	mov	r1, r5
	mov	r2, r8
	ldr	r3, =COMMENT | 1
	blx	r3
1:
	.endif
	.ifdef TOTAL
	mov	r0, r5
	mov	r1, r8
	bl	parse + TOTAL - OGG
	.endif
	mov	r0, r5
	movs	r1, #'='
	bl	CAPITALS
	adr	r0, names
1:	ldrb	r2, [r0], #1		@ the field
	cmp	r2, #0xff
	beq	next
	mov	r1, r5
	movs	r3, #0
2:	ldrb	ip, [r0], #1
	ldrb	lr, [r1], #1
	cmp	ip, lr
	it	ne
	movne	r3, #1
	cmp	ip, #'='
	bne	2b
	cmp	r3, #0
	bne	1b
	adds	r3, r5, r2
	ldrb	r0, [r3, #WANTED]
	cmp	r0, #1
	bne	next
	ldr	r0, [r5, #FIELDS]
	adds	ip, r0, r2
	ldrb	ip, [ip, #SIZES]
	cmp	ip, #0
	beq	next
	movs	r6, #0
	strb	r6, [r3, #WANTED]
	movs	r6, #1
	ldr	r0, [r0, r2, lsl #2]
3:	subs	ip, #1
	beq	4f
	ldrb	r3, [r1], #1
	strb	r3, [r0], #1
	cmp	r3, #0
	bne	3b
	b	next
4:	movs	r3, #0
	strb	r3, [r0]
	b	next

@ Returns the next four bytes.
number:
	push	{r3, lr}
	movs	r1, #4
	bl	read
	cmp	r0, #0
	it	ne
	ldrne	r0, [r5]
	pop	{r3, pc}

@ Read r1 bytes, also over several pages. The first 64 go to LINE. Returns 0 if there is no further page.
read:
	push	{r4, r8, r9, lr}
	mov	r4, r5
	mov	r8, r1
1:	cmp	r8, #0
	beq	4f
	cbz	r7, page
	mov	r9, r8
	cmp	r9, r7
	it	hi
	movhi	r9, r7
	add	r1, r5, #LINE_SIZE
	subs	r1, r4
	beq	2f
	cmp	r9, r1
	it	hi
	movhi	r9, r1
	mov	r0, r4
	mov	r1, r9
	add	r4, r9
	bl	READ
	b	3f
2:	mov	r0, r9
	bl	SEEK
3:	sub	r7, r9
	sub	r8, r9
	b	1b
4:	movs	r0, #1
5:	pop	{r4, r8, r9, pc}

page:
	sub	sp, #8			@ reading it at once would take more stack than any stock parser
	mov	r0, sp
	movs	r1, #4
	bl	READ
	ldr	r0, [sp]
	ldr	r1, ='O' | 'g' << 8 | 'g' << 16 | 'S' << 24
	cmp	r0, r1
	bne	8f
	movs	r0, #SEGMENTS - 4
	movs	r1, #0
	bl	SEEK
	mov	r0, sp
	movs	r1, #1
	bl	READ
	ldrb	r9, [sp]
6:	cmp	r9, #0
	beq	7f
	mov	r0, sp
	movs	r1, #1
	bl	READ
	ldrb	r0, [sp]
	add	r7, r0
	sub	r9, #1
	b	6b
7:	add	sp, #8
	b	1b
8:	add	sp, #8
	movs	r0, #0
	b	5b

@ The number of a field, and its name in the comments. Fields 0 to 5: title, artist, album, genre, disc number, track number
names:
	.ascii	"\000TITLE=\001ARTIST=\002ALBUM=\003GENRE=\005TRACKNUMBER="
	.if SHIFT
	.ascii	"\004DISCNUMBER="
	.endif
	.byte	0xff
	.pool
