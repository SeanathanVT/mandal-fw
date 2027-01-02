@ The parser of Ogg Vorbis and FLAC comments, in place of the two stock ones. The one for Ogg looks for the start of the comments without reading the
@ pages, takes the page headers inside them for text, and knows no track number.
@ player_patch.py defines READER, SHIFT (as in formats.s) and OGG, the address of this bank. In mengine.ap also TRACKS, as in mengine.s.
	.syntax unified
	.cpu cortex-m3
	.thumb

	.equ INIT, parse + READER + SHIFT + 0xf4 - OGG
	.equ READ, parse + READER + SHIFT + 0x11a - OGG	@ r0: buffer, r1: size
	.equ SEEK, parse + READER + SHIFT + 0x1d6 - OGG	@ r0: distance, r1: 0
	.equ TEXT, parse + 0x1db36504 - 0x1dab6500	@ in text.s, with these flags
	.equ PAGES, 0x10
	.equ START_SHIFT, 8
	.equ END_SHIFT, 16
	.equ READ_MORE, 8		@ in its structure
	.equ IN_PAGE, 12		@ r7, behind that structure
	.equ CAPITALS, parse + READER + SHIFT + 0x240 - OGG	@ r0: text, r1: the character to stop at
	.equ LINE, READER + 0x53c	@ 64 bytes, and one that is always 0
	.equ WANTED, 0x57d - 0x53c	@ from LINE. One byte for each field, 1 until its text was found
	.equ FIELDS, 0x590 - 0x53c	@ from LINE, as in formats.s
	.equ SIZES, 0x18
	.equ TRACK, 5
	.equ TOTAL, 6			@ not a field of the reader
	.equ OWNER, 6			@ the same, in playlist.ap
	.equ OWNER_SIZE, 26		@ before the track text, as in guard.s
	.equ LINE_SIZE, 64
	.equ SEGMENTS, 26		@ in the page header: their number, then one byte with the size of each
	.equ MAX_PAGES, 8		@ before the comments

	.text
@ Returns 1 if a text was found.
@ r4: pages or comments left, r5: LINE, r6: result, r7: bytes left in the page, r8: bytes left of the comment, r9: its bytes in LINE. The reader does not need r8 and r9 back
parse:
	adr	r2, more
	adds	r2, #1
	push	{r0, r1, r2, r3, r4, r5, r6, r7, lr}	@ room for the structure of text.s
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
	add	sp, #16
	pop	{r4, r5, r6, r7, pc}

@ Replaces the code for the comments of FLAC files, which are like one page. r0: their size
	.org	0x40
flac:
	movs	r2, #0
	push	{r0, r1, r2, r3, r4, r5, r6, r7, lr}
	ldr	r5, =LINE
	movs	r6, #0
	mov	r7, r0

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
	cmp	r0, #LINE_SIZE
	it	hi
	movhi	r0, #LINE_SIZE
	mov	r9, r0
	sub	r8, r0
	mov	r1, r0
	bl	read
	cmp	r0, #0
	beq	done
	movs	r0, #0
	strb	r0, [r5, r9]
	mov	r0, r5
	movs	r1, #'='
	bl	CAPITALS
	adr	r0, names
1:	ldrb	r2, [r0], #1		@ the field
	cmp	r2, #0xff
	beq	skip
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
	ldr	r0, [r5, #FIELDS]
	.ifdef TRACKS
	cmp	r2, #TOTAL
	beq	total
	.endif
	.if SHIFT
	cmp	r2, #OWNER
	beq	owner
	.endif
	adds	r3, r5, r2
	ldrb	ip, [r3, #WANTED]
	cmp	ip, #1
	bne	skip
	adds	ip, r0, r2
	ldrb	ip, [ip, #SIZES]
	cmp	ip, #0
	beq	skip
	movs	r6, #0
	strb	r6, [r3, #WANTED]
	movs	r6, #1
	ldr	r0, [r0, r2, lsl #2]
store:
	strd	ip, r0, [sp]
	subs	r1, r5
	lsls	r2, r1, #START_SHIFT
	orr	r2, r2, r9, lsl #END_SHIFT
	cmp	r7, r8			@ with the rest in this page, text.s reads it with less stack
	bhs	1f
	ldr	r0, [sp, #READ_MORE]
	cmp	r0, #0
	beq	done			@ a damaged FLAC file
	orr	r2, #PAGES
1:	mov	r9, r2
	str	r7, [sp, #IN_PAGE]
	mov	r1, r8
	mov	r0, sp
	bl	TEXT
	ldr	r7, [sp, #IN_PAGE]
	tst	r9, #PAGES
	itt	eq
	subeq	r7, r8
	addeq	r7, r0
	mov	r8, r0
skip:
	cmp	r4, #0			@ the last one is often a cover, and skipping it would read each of its pages
	beq	done
	mov	r1, r8
	bl	read
	cmp	r0, #0
	bne	next
	b	done

	.if SHIFT
owner:
	ldrb	r3, [r0, #SIZES + 4]
	cmp	r3, #0			@ the audiobook scan
	beq	skip
	mov	ip, #OWNER_SIZE
	ldr	r0, [r0, #TRACK * 4]
	subs	r0, #OWNER_SIZE
	ldrb	r3, [r0]
	cmp	r3, #0
	bne	skip			@ the first one wins
	b	store
	.endif

	.ifdef TRACKS
total:
	movs	r2, #0
1:	ldrb	r3, [r1], #1
	subs	r3, #'0'
	cmp	r3, #9
	bhi	2f
	add	r2, r2, r2, lsl #2
	add	r2, r3, r2, lsl #1
	cmp	r2, #255		@ all that the packet has room for
	bls	1b
	movs	r2, #0
2:	strb	r2, [r0, #TRACKS]
	b	skip
	.endif

@ For text.s. r0: buffer, r1: size, r11: the structure, whose first two words are free by now
	.balign	4
more:
	push	{lr}
	strd	r5, r7, [fp]
	ldr	r5, =LINE
	ldr	r7, [fp, #IN_PAGE]
	bl	read_to
	str	r7, [fp, #IN_PAGE]
	ldrd	r5, r7, [fp]
	pop	{pc}

@ Returns the next four bytes.
number:
	push	{r3, lr}
	movs	r1, #4
	bl	read
	cmp	r0, #0
	it	ne
	ldrne	r0, [r5]
	pop	{r3, pc}

@ Read r1 bytes, also over several pages, to r0 or to LINE, up to its end. Returns 0 if there is no further page.
read:
	mov	r0, r5
read_to:
	push	{r4, r8, r9, lr}
	mov	r4, r0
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
	strb	r0, [r4]		@ the text ends here
	b	5b

@ The number of a field, and its name in the comments. Fields 0 to 5: title, artist, album, genre, disc number, track number
names:
	.ascii	"\000TITLE=\001ARTIST=\002ALBUM=\003GENRE=\005TRACKNUMBER="
	.if SHIFT
	.ascii	"\004DISCNUMBER=\006ALBUMARTIST=\006ALBUM ARTIST="
	.endif
	.ifdef TRACKS
	.ascii	"\006TRACKTOTAL=\006TOTALTRACKS="
	.endif
	.byte	0xff
	.pool
