@ Ends a tag parser that would never return: stock ones loop on some damaged or incomplete files.
@ One source for the four copies of the reader, at the end of the reader's bank. Texts found so far are kept.
@ In playlist.ap it also reads the album artist, which the parsers do not know.
@ player_patch.py defines READER and SHIFT, as in formats.s.
	.syntax unified
	.cpu cortex-m3
	.thumb

	.equ HERE, READER + 0x598
	.equ MOUNT, start + SHIFT + 0x29c - 0x598	@ these two hold pointers to the file system's handles
	.equ FILE, start + SHIFT + 0x2a0 - 0x598
	.equ READ, start + SHIFT + 0x11a - 0x598
	.if SHIFT			@ playlist.ap has its two system call stubs the other way round
	.equ SYSTEM, start + 0x300 - 0x598
	.else
	.equ SYSTEM, start + 0x30a - 0x598
	.endif
	.equ SEEK, start + SHIFT + 0x1d6 - 0x598
	.equ SECTOR, 512
	.equ POSITION, READER + 0x588
	.equ FIELDS, READER + 0x590	@ as in formats.s
	.equ WANTED, READER + 0x57d	@ one byte for each field, zero once its tag was found
	.equ SPARE, 4			@ the field of the disc number
	.equ SPARE_TEXT, 4 * SPARE
	.equ TRACK_TEXT, 4 * 5
	.equ SPARE_SIZE, 0x18 + SPARE
	.equ DISC, 0x68			@ from the track text in the record, as in playlist.s
	.equ DISC_SIZE, 8
	.equ OWNER, -26			@ the same for the album artist: free until names in playlist.s fills in the genre
	.equ OWNER_SIZE, 26
	.equ COMMENT, 0x18041770	@ comment in playlist.s
	.equ GET_SIZE, 9
	.equ MAX_READS, 0x4000		@ of 64 bytes at most, for a loop that stays inside the file

	.text
@ Call the parser at r2 with the arguments r0 and r1. Returns its result, or 0 if it was ended.
start:
	mov	ip, sp
	adr	r3, state
	stmia	r3!, {r4, r5, r6, r7, ip, lr}
	push	{r0, r1, r2, lr}
	mov	r0, #MAX_READS
	str	r0, [r3, #4]
	mov	r0, #-1			@ no limit if the size is not known
	str	r0, [r3]
	mov	r1, r3
	ldr	r2, FILE
	ldr	r2, [r2]
	ldr	r0, MOUNT
	ldr	r0, [r0]
	movs	r3, #GET_SIZE
	push	{r3, r4}
	movs	r3, #0
	bl	SYSTEM
	add	sp, #8
	.if SHIFT
	b	clear
	.else
	pop	{r0, r1, r2, lr}
	bx	r2
	.endif

@ Replaces the start of READ.
	.org	0x40
guard:
	adr	r3, state
	ldr	ip, [r3, #24]
	ldr	r2, =POSITION
	ldr	r2, [r2]
	cmp	r2, ip
	bhs	1f
	ldr	r2, [r3, #28]
	subs	r2, #1
	str	r2, [r3, #28]
	beq	1f
	.if SHIFT
	strd	r0, r1, [r3, #32]
	str	lr, [r3, #40]
	bl	2f
	b	album_artist
2:
	.endif
	cmp	r1, #SECTOR
	bls	read
	push	{r3, lr}
	bl	read
	pop	{r3, lr}
	ldr	r1, =POSITION		@ READ loads only the next sector, but this text can end after it
	ldr	r1, [r1]
	movs	r0, #0
	b.w	SEEK
read:
	push	{r3, r4, r5, r6, r7, r8, r9, lr}
	b.w	READ + 4
1:	ldmia	r3, {r4, r5, r6, r7, ip, lr}
	mov	sp, ip
	movs	r0, #0
	bx	lr

	.if SHIFT
@ The rest of start. Forget the texts of the last song, unless the caller wants no disc number (the audiobook scan).
clear:
	ldr	r3, =FIELDS
	ldr	r3, [r3]
	ldrb	r0, [r3, #SPARE_SIZE]
	cbz	r0, 1f
	movs	r1, #0
	ldr	r0, [r3, #TRACK_TEXT]
	strh	r1, [r0, #OWNER]
	adds	r0, #DISC
	strh	r1, [r0]
	str	r0, [r3, #SPARE_TEXT]
	movs	r1, #DISC_SIZE
	strb	r1, [r3, #SPARE_SIZE]
1:	pop	{r0, r1, r2, lr}
	bx	r2

@ After each read of a parser. The name of the album artist becomes that of the disc number, whose field then points to
@ the text of the album artist. Ogg and FLAC files have name and text in one read. r0: the result
album_artist:
	adr	r3, state
	ldrd	r1, r2, [r3, #32]	@ the text and its size
	ldr	lr, [r3, #40]
	push	{r0, r4, r5, lr}
	ldr	r5, =FIELDS
	ldr	r4, [r5]
	ldrb	r0, [r4, #SPARE_SIZE]
	cmp	r0, #0
	beq	9f
	ldr	r3, [r1]
	cmp	r2, #11			@ ID3v2.3 and v2.4
	bne	1f
	ldr	r0, ='T' | 'P' << 8 | 'O' << 16 | 'S' << 24
	cmp	r3, r0
	beq	disc
	ldr	r2, ='T' | 'P' << 8 | 'E' << 16 | '2' << 24
	cmp	r3, r2
	bne	9f
	str	r0, [r1]
	b	owner
1:	cmp	r2, #7			@ ID3v2.2
	bne	2f
	lsls	r3, r3, #8
	ldr	r0, ='T' << 8 | 'P' << 16 | 'A' << 24
	cmp	r3, r0
	beq	disc
	add	r0, #('2' - 'A') << 24
	cmp	r3, r0
	bne	9f
	movs	r0, #'A'
	strb	r0, [r1, #2]
	b	owner
2:	cmp	r2, #8			@ M4A, after the size of the item
	bne	3f
	ldr	r3, [r1, #4]
	ldr	r0, ='a' | 'A' << 8 | 'R' << 16 | 'T' << 24
	cmp	r3, r0
	bne	9f
	ldr	r0, =0xa9 | '=' << 8 | '=' << 16 | '=' << 24
	str	r0, [r1, #4]
owner:
	ldr	r0, [r4, #TRACK_TEXT]
	subs	r0, #-OWNER
	movs	r1, #OWNER_SIZE
	b	4f
disc:
	ldr	r0, [r4, #TRACK_TEXT]
	adds	r0, #DISC
	movs	r1, #DISC_SIZE
4:	str	r0, [r4, #SPARE_TEXT]
	strb	r1, [r4, #SPARE_SIZE]
	movs	r1, #1
	strb	r1, [r5, #WANTED + SPARE - FIELDS]
	b	9f

3:	bls	9f			@ Ogg and FLAC
	ldr	r0, [r4, #TRACK_TEXT]
	ldr	r3, =COMMENT | 1
	blx	r3
9:	pop	{r0, r4, r5, pc}

	.endif

	.pool
	.balign	4
state:	.space	32			@ r4 to r7, sp, lr, size of the file, reads left
	.if SHIFT
	.space	12			@ the arguments of the last read, and its lr
	.endif
